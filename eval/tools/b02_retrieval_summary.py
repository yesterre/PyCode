"""Score B02 receipts against frozen evidence and print only publishable aggregates."""
import argparse
from collections import Counter
from fractions import Fraction
import json
from math import ceil
import re
from statistics import mean, median

from b01_index import check, sha
from b02_live import B02, read


def coverage(evidence, fact, commit):
    return any(e["commit_sha"] == commit and e["path"] == fact["path"]
               and e["coverage"] != "unavailable" and e["start_line"] is not None
               and e["end_line"] is not None
               and e["start_line"] <= fact["start"] <= fact["end"] <= e["end_line"] for e in evidence)


def grade(receipt, label):
    commit, units = label["commit"],label["units"]
    top, rendered = receipt["top"],receipt["rendered"]
    recall = Fraction(sum(coverage(top,u,commit) for u in units),len(units))
    visible = Fraction(sum(coverage(rendered,u,commit) for u in units),len(units))
    rank = next((i for i,e in enumerate(top,1) if any(coverage([e],u,commit) for u in units)),None)
    return dict(recall_at_6=recall,visible_coverage=visible,mrr_at_6=Fraction(1,rank) if rank else Fraction(0),
                **{f"hit_at_{k}":int(rank is not None and rank<=k) for k in (1,3,6)})


def timings(values):
    if not values:
        return None
    return dict(p50=median(values),p95=sorted(values)[ceil(.95*len(values))-1])


def aggregate(rows, labels, group):
    receipts = [(row,row["groups"][group]) for row in rows if group in row["groups"]]
    scores = [grade(r,labels[row["id"]]) for row,r in receipts]
    return dict(measured=len(scores),
                **({k:float(mean(s[k] for s in scores)) for k in scores[0]} if scores else {}),
                fuse_pack_ms=timings([r["duration_ms"] for _,r in receipts]),
                render_ms=timings([r["render_ms"] for _,r in receipts]),
                prompt_bytes=timings([r["prompt_bytes"] for _,r in receipts]),
                projected_input_bound=timings([r["projected_input_upper_bound"] for _,r in receipts]),
                channels=dict(Counter(c for _,r in receipts for c in r["selected_sources"])),
                statuses=dict(Counter(r["status"] for _,r in receipts)))


def pair(rows, labels, group, base):
    deltas = [grade(r["groups"][group],labels[r["id"]])["recall_at_6"] -
              grade(r["groups"][base],labels[r["id"]])["recall_at_6"]
              for r in rows if group in r["groups"] and base in r["groups"]]
    return dict(n=len(deltas),mean_recall_difference=float(mean(deltas)) if deltas else None,
                wins=sum(d>0 for d in deltas),ties=sum(d==0 for d in deltas),losses=sum(d<0 for d in deltas))


def summarize(out):
    receipt = read(out/"freeze-receipt.json")
    raw = out/"frozen-labels.json"
    check(sha(raw.read_bytes()) == receipt["labels_sha256"], "evidence labels changed")
    labels = read(raw)["questions"]
    directory = out/"retrieval-live"
    if not directory.is_dir():
        directory = out/"retrieval-offline"
    traces = {p.stem:read(p) for p in directory.glob("*.json")}
    check(all(t["freeze_sha256"] == receipt["labels_sha256"] for t in traces.values()), "trace freeze")
    rows = [r for t in traces.values() for r in t["rows"]]
    check(len(rows)==len(labels)==receipt["questions"] and {r["id"]:r["commit"] for r in rows} ==
          {k:v["commit"] for k,v in labels.items()}, "trace coverage")
    requests = out/"live-vectors/requests"
    attempts = list(requests.glob("*.attempt.json"))
    usage = [read(p)["usage"] for p in requests.glob("*.usage.json")]
    failure_receipts = [read(p) for p in requests.glob("*.failure.json")]
    failures = Counter(v["code"] for v in failure_receipts)
    http_failures = Counter(str(v["transport"]["http_status"]) for v in failure_receipts if v.get("transport"))
    def grouped(subset):
        return dict(groups={g:aggregate(subset,labels,g) for g in "ABCDE"},
                    paired={f"{g}-{b}":pair(subset,labels,g,b) for g,b in
                            (("B","A"),("C","A"),("D","A"),("E","D"))})
    common = [r for r in rows if set(r["groups"]) == set("ABCDE")]
    replays = [r["replay"] for r in rows]
    return dict(questions=len(rows),necessary_units=receipt["units"],reviewed_questions=receipt["reviewed_questions"],
                label_status="provisional_codex_annotated", **grouped(rows),
                common_vector_subset=dict(n=len(common),**grouped(common)),
                by_repo={k:grouped(t["rows"]) for k,t in sorted(traces.items())},
                replay=dict(vector_attempted=sum(r["vector_attempted"] for r in replays),
                            vector_selected=sum("vector" in r["selected_sources"] for r in replays),
                            skipped=dict(Counter(r["skip_reason"] for r in replays if r["skip_reason"])),
                            diagnostics=dict(Counter(k for r in replays for k in r["diagnostics"])),
                            cached_retrieval_ms=timings([r["duration_ms"] for r in replays])),
                cost=dict(embedding_attempts=len(attempts),reported_usage_requests=len(usage),
                          prompt_tokens=sum(x.get("prompt_tokens",0) for x in usage),
                          total_tokens=sum(x.get("total_tokens",0) for x in usage),
                          failures=dict(failures),known_failure_http_status=dict(http_failures),generation_calls=0),
                shared_candidate_ms={k:timings([v for r in rows if
                     (v:=r["shared_candidate_ms"][k]) is not None])
                     for k in ("lexical","cosine","embedding_request")})


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",required=True)
    args=parser.parse_args()
    check(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,60}",args.run),"run ID")
    print(json.dumps(summarize(B02/args.run),ensure_ascii=False,indent=2,allow_nan=False))
