"""Recheck private receipts and print a bounded B01 summary, never raw data."""
import argparse
import json
from math import ceil
import re

from b01_index import BASE, ROOT, PLAN, check, sha


def read(path):
    return json.loads(path.read_bytes())


def summarize(run):
    out = BASE/run
    build = out/"build"
    old = read(ROOT/"eval/results/B01/20261223-offline-03/summary.json")
    replay = read(out/"summary.json")
    diff = sorted(k for k in old.keys() | replay.keys() if old.get(k) != replay.get(k))
    check(set(diff) <= {"run", "python"}, "historical replay differs")
    plan = read(PLAN)
    cfg = read(build/"config.json")
    repos = []
    for r in plan["repositories"]:
        name = r["repo"].split("/")[-1]
        data = read(build/(name+".json"))
        check(data["status"] == "validated" and data["commit"] == r["source_commit"]
              and data["parsed"] == r["python_paths"] and not read(build/(name+"-errors.json")), name)
        for key, meta in data["artifacts"].items():
            check(sha((build/"artifacts"/name/key).read_bytes()) == meta["sha256"], "artifact")
        segments = read(build/(name+"-segments.json"))
        check(len(segments) == data["segments"] and len({s["id"] for s in segments}) == len(segments)
              and len({s["chunk_id"] for s in segments}) == data["chunks"]
              and sum(s["chars"] for s in segments) == data["input_chars"]
              and sum(s["bytes"] for s in segments) == data["utf8_bytes"]
              and ceil(len(segments)/cfg["embedding"]["batch_size"]) == data["batches"], "segment totals")
        repos.append({k:data[k] for k in ("name", "commit", "tree", "inventory_sha256", "files",
            "python_files", "parsed", "parse_errors", "symlinks", "submodules", "graph_schema",
            "engine_seconds", "chunks", "segments", "batches", "input_chars", "utf8_bytes",
            "prospective_fingerprint")} | {"chunks_sha256":data["artifacts"]["chunks.json"]["sha256"]})
    totals = {k:sum(d[k] for d in repos) for k in ("files", "python_files", "parsed", "parse_errors",
              "chunks", "segments", "batches", "input_chars", "utf8_bytes")}
    totals["attempt_ceiling_single_build"] = totals["batches"]*(cfg["embedding"]["max_retries"]+1)
    traces = {}
    for name in ["flask", "sqlfluff"]:
        trace = read(out/("mock-"+name)/"trace.json")
        rows = {x["case"]:x for x in trace["records"]}
        baseline = rows["natural" if name == "flask" else "sqlfluff-40"]
        check(baseline["vector_attempted"] == 1 and baseline["vector_returned"] > 0
              and rows["outage"]["fallback_code"] == "vector_provider_failed"
              and rows["restored"]["prompt_sha256"] == baseline["prompt_sha256"], "mock trace")
        check(all(x["fast_stop"] == "final" and x["paid_calls"] == 0 for x in rows.values()), "stub")
        traces[name] = trace
    smoke = read(out/"smoke/pycode.json")
    check(smoke["commit"] == plan["pycode_reference"] and len(smoke["fast"]) == 2, "smoke")
    return dict(phase="B01", run=run, scope="offline", paid_calls=0, live_vectors=False,
        live_llm=False, replay_differences=diff, qa=replay["qa"], review=read(out/"scoring/audit.json"),
        routes=replay["development_routes"], historical_probes=replay["probes"],
        repositories=repos, totals=totals, mock_fast_traces=traces,
        pycode_smoke=dict(parsed=smoke["parsed"], commit=smoke["commit"], cases=smoke["fast"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    run = parser.parse_args().run
    check(re.fullmatch("[a-z0-9][a-z0-9_-]{0,60}", run), "run")
    print(json.dumps(summarize(run), ensure_ascii=False, indent=2))
