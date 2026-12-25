"""Recompute publishable B04 counts without exposing account or task identifiers."""
import argparse
from collections import Counter
import json
import re
from statistics import median

from b01_index import check
from b04_run import DEPENDENCY_FAULTS, RACE_SIZES, WORKER_FAULTS
from b04_stack import B04, read


def group(rows):
    return dict(rounds=len(rows),
        rounds_meeting_all_checks=sum(all(x["checks"].values()) for x in rows),
        failed_checks=dict(Counter(k for x in rows for k,v in x["checks"].items() if not v)))


def tally(values):
    return dict(sorted(Counter(values).items()))


def summarize(home):
    manifest=read(home/"manifest.json")
    result=dict(run=manifest["run"],reference=manifest["reference"],external_llm_calls=0,
                external_embedding_calls=0,limits=manifest["limits"],
                fixture={key:manifest[key] for key in ("worker_concurrency","active_task_quota","agent_rate")},
                races={},faults={})
    for stage,total in RACE_SIZES.items():
        folder=home/stage
        phases={}
        for name in ("quota","idempotency","version"):
            rows=[read(p) for p in sorted(folder.glob(f"{name}-[0-9]*.json"))]
            plan=group(rows)|dict(planned=total)
            if name in ("quota","idempotency"):
                statuses=Counter()
                for row in rows:
                    statuses.update(row["responses"])
                plan["responses"]=dict(statuses)
            if name=="quota":
                plan["peak_committed_active"]=max((n for row in rows for n in row["active_counts"]),default=None)
                drain=folder/"quota-drain.json"
                if drain.exists():
                    plan["drain"]=read(drain)
            elif name=="idempotency":
                plan["changed_payload_statuses"]=tally(str(row["changed"]["status"]) for row in rows)
                plan["second_owner_statuses"]=tally(str(row["other"]["status"]) for row in rows)
            elif name=="version":
                plan["cross_owner_requests"]=sum(len(row["foreign"]) for row in rows)
                plan["cross_owner_statuses"]=tally(str(status) for row in rows for status in row["foreign"])
                plan["archive_analysis_and_reindex_statuses"]=tally(
                    "/".join(map(str,row["race"])) for row in rows)
            phases[name]=plan
        result["races"][stage]=phases
    for mode in WORKER_FAULTS+DEPENDENCY_FAULTS:
        rows=[read(p) for p in sorted((home/"faults").glob(f"{mode}-[0-9]*.json"))]
        elapsed=[r["elapsed_seconds"] for r in rows]
        outcomes=[r["terminal"] if "terminal" in r else r["failure"] for r in rows]
        stats=group(rows)|dict(planned=5,
            terminal=tally(r["status"] for r in outcomes),
            error_codes=tally(r["error_code"] for r in outcomes if r["error_code"]),
            attempts=tally(str(r["attempt_count"]) for r in outcomes),
            minimum_seconds=min(elapsed,default=None),median_seconds=median(elapsed) if elapsed else None,
            maximum_seconds=max(elapsed,default=None))
        if mode=="publish-down":
            stats["publication_attempts"]=tally(str(r["enqueue_attempt_count"]) for r in outcomes)
        if mode=="stream-down":
            stats["live_gaps"]=sum(r["fault_delivery"]["gaps"] for r in rows)
            stats["terminal_replay_gaps"]=sum(r["replay"]["gaps"] for r in rows)
        if mode in ("model-timeout","model-invalid"):
            stats["healthy_control_terminal"]=tally(r["healthy_control"]["status"] for r in rows)
        result["faults"][mode]=stats
    state=home/"final-state.json"
    if state.exists():
        result["final_state"]=read(state)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",required=True)
    args=parser.parse_args()
    check(re.fullmatch("[a-z0-9][a-z0-9_-]{0,35}",args.run),"B04 run ID")
    print(json.dumps(summarize(B04/args.run),ensure_ascii=False,indent=2,allow_nan=False))
