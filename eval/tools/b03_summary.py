"""Aggregate B03 private receipts without exposing account, task or container identifiers."""
import argparse
from collections import Counter
import json
import re
from statistics import median

from b01_index import check
from b03_load import millis, stamp
from b03_stack import B03, read


def without(value,*keys):
    return {k:v for k,v in value.items() if k not in keys}


def read_suite(folder):
    result={}
    for path in sorted(folder.glob("*.json")):
        phase=read(path)
        result.setdefault(str(phase["concurrency"]),[]).append(phase)
    return {level:dict(rounds=[without(p,"rows","resources") for p in rows],
                      median_rps=median(p["rps"] for p in rows),
                      pooled_latency=millis([r["ms"] for p in rows for r in p["rows"]]),
                      pooled_by_endpoint={op:millis([r["ms"] for p in rows for r in p["rows"] if r["op"]==op])
                                          for op in sorted({r["op"] for p in rows for r in p["rows"]})},
                      total_requests=sum(len(p["rows"]) for p in rows),
                      non_200=sum(sum(n for code,n in p["statuses"].items() if code!="200") for p in rows),
                      max_db_checked_out=max((v["checked_out"] for p in rows for v in p["resources"]),default=None),
                      peak_backend_rss_bytes=max((v["peak_rss_bytes"] for p in rows for v in p["resources"]),default=None))
            for level,rows in sorted(result.items(),key=lambda pair:int(pair[0]))}


def sse_totals(phase):
    rows=phase["rows"]
    deliveries=[r["first_ms"]+(e["arrival"]-r["events"][0]["arrival"])*1000
                for r in rows if r.get("events") for e in r["events"]]
    return dict(without(phase,"rows"),
        complete=sum(r["complete"] for r in rows), connections=len(rows),
        gaps=sum(r.get("gaps",0) for r in rows), missing=sum(r.get("missing",0) for r in rows),
        duplicates=sum(r.get("duplicates",0) for r in rows),out_of_order=sum(r.get("out_of_order",0) for r in rows),
        errors=dict(Counter(r["client_error"] for r in rows if "client_error" in r)),
        first=millis([r["first_ms"] for r in rows if r.get("first_ms") is not None]),
        event_since_subscribe=millis(deliveries),
        reconnect=millis([r["reconnect_ms"] for r in rows if r.get("reconnect_ms") is not None]))


def container_peaks(out):
    path=out/"container-stats.jsonl"
    peaks={}
    if not path.exists():
        return peaks
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row=json.loads(line)["data"]
        except json.JSONDecodeError:
            continue  # A reader may run while the monitor is appending the last line.
        role=row["Name"].rsplit("-",2)[-2]
        cpu=float(row["CPUPerc"].rstrip("%"))
        mem=float(row["MemPerc"].rstrip("%"))
        v=peaks.setdefault(role,dict(samples=0,peak_cpu_percent=0.,peak_memory_percent=0.))
        v.update(samples=v["samples"]+1,peak_cpu_percent=max(cpu,v["peak_cpu_percent"]),
                 peak_memory_percent=max(mem,v["peak_memory_percent"]))
    return peaks


def server_queue(phase):
    intervals=[]
    for row in phase["rows"]:
        mark=row.get("worker_started_at") or row.get("observed_start")
        if mark and "queue_ms" in row:
            started=stamp(mark)
            created=stamp(row["created_at"]) if row.get("created_at") else started-row["queue_ms"]/1000
            intervals.append((created,started))
    if not intervals:
        return None
    start=min(c for c,_ in intervals)
    midpoint=int(phase["actual_seconds"]/2)
    cutoff=int(phase["actual_seconds"])
    return [sum(c<=start+t<s for c,s in intervals) for t in range(midpoint,cutoff)]


def capacity_suite(folder, *, include_superseded=False):
    result={}
    for p in sorted(folder.glob("*.json")):
        if not include_superseded and re.fullmatch(r"capacity-c[1248]",folder.name) and p.stem.startswith("mixed-"):
            continue
        phase=read(p)
        public=without(phase,"rows","queue_samples")
        if not p.stem.endswith("-base"):
            baseline=read(folder/f"{phase['scenario']}-base.json")
            second_half=server_queue(phase)
            sustained_growth=(second_half is not None and len(second_half)>=10 and
                              median(second_half[-5:])>median(second_half[:5]))
            errors=sum(count for status,count in phase["statuses"].items() if status not in {"202","429"})
            public["acceptance_checks"]=dict(
                queue_stable=second_half is not None and not sustained_growth,
                accepted_success=bool(phase["accepted"]) and phase["completed"]/phase["accepted"]>=.99,
                unexpected_http_below_1pct=bool(phase["submitted"]) and errors/phase["submitted"]<.01,
                submit_p95_within_twice_baseline=bool(phase["submit"]["p95_ms"]) and
                    phase["submit"]["p95_ms"]<=2*baseline["submit"]["p95_ms"],
                no_admission_rejections="429" not in phase["statuses"],
                host_reached_target=phase["observed_rps"]>=phase["target_rps"]*.90)
            public["estimated_server_queue_second_half_max"]=max(second_half,default=0) if second_half is not None else None
        result[p.stem]=public
    return result


def summarize(out):
    result=dict(run=out.name,reference=read(out/"manifest.json")["reference"],
                read=read_suite(out/"read"),login=read_suite(out/"login"),
                capacity={p.name:capacity_suite(p) for p in sorted(out.glob("capacity-*"))},
                sse=[sse_totals(read(p)) for p in sorted((out/"sse").glob("*.json"))],
                resources=container_peaks(out),external_models=0)
    if (out/"smoke.json").exists():
        result["smoke"]=[sse_totals(p) for p in read(out/"smoke.json")]
    if (out/"read-smoke-validated.json").exists():
        result["read_smoke"]=without(read(out/"read-smoke-validated.json"),"rows","resources")
    if (out/"single-user.json").exists():
        result["single_user"]=without(read(out/"single-user.json"),"rows")
    if (out/"capacity-confirmed.json").exists():
        result["capacity_confirmation"]=read(out/"capacity-confirmed.json")
    if (out/"final-active-tasks.txt").exists():
        result["final_active_tasks"]=int((out/"final-active-tasks.txt").read_text().strip())
    if (out/"mock-calls.jsonl").exists():
        calls=[json.loads(l) for l in (out/"mock-calls.jsonl").read_text(encoding="utf-8").splitlines()]
        result["local_model_fixture"]=dict(total=len(calls),
            by_stage=dict(Counter(x["stage"] for x in calls)),
            by_delay_seconds=dict(Counter(str(x["fixture_delay"]) for x in calls)))
    b14=sorted((out/"b14").glob("*.json"))
    if b14:
        data=read(b14[-1])
        result["b14"]=dict(completed_index_tasks=data.get("completed_index_tasks"),
            phases=[{k:p[k] for k in ("concurrency","observed_http_requests","requests_per_second","accepted_tasks")}
                    for p in data["phases"]])
    return result


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run",required=True)
    args=ap.parse_args()
    check(re.fullmatch("[a-z0-9][a-z0-9_-]{0,45}",args.run),"run ID")
    print(json.dumps(summarize(B03/args.run),ensure_ascii=False,indent=2,allow_nan=False))
