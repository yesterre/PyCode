"""Prepare blind B05 review packets and aggregate confirmed rubric grades."""
import argparse
from collections import Counter
import hashlib
import hmac
import json
from random import Random
import re

from b01_index import ROOT, check
from b03_stack import read


B05 = ROOT / "tests/benchmarks/B05"


def samples(home, phases):
    questions = read(home / "questions.json")
    by_id = {case["id"]: case for group in ("formal", "supplement") for case in questions[group]}
    labels = read(home / "scoring/formal-rubric.json")["cases"]
    labels.update({row["id"]: row for row in read(home / "scoring/supplement-labels.json")})
    secret = read(home / "admin.json")["account_password"].encode()
    rows = []
    for phase in phases:
        for path in (home / phase).glob("*.json"):
            receipt = read(path)
            case = by_id[receipt["case"]]
            blind = hmac.new(secret, receipt["run"]["id"].encode(), hashlib.sha256).hexdigest()[:10]
            rows.append(dict(blind_id=blind, phase=phase, strategy=receipt["strategy"], case=case,
                rubric=labels[case["id"]], answer=receipt["run"].get("result"), status=receipt["status"]))
    check(len({row["blind_id"] for row in rows}) == len(rows), "duplicate blind ID")
    return sorted(rows, key=lambda row: row["blind_id"])


def packets(rows, ids):
    return [dict(id=row["blind_id"], source=row["case"]["repo"], commit=row["case"]["commit"],
                 question=row["case"]["question"], facts=row["rubric"]["facts"], evidence=row["rubric"]["evidence"],
                 answer=row["answer"]) for row in rows if row["status"] == "answered"
                 and (not ids or row["blind_id"] in ids)]


def aggregate(home, rows):
    scored = {}
    by_id = {r["blind_id"]: r for r in rows}
    for path in (home / "scoring").glob("grades-*.json"):
        for grade in read(path):
            uid = grade["id"]
            if uid not in by_id:
                continue
            check(uid not in scored, "duplicate review grade")
            limit = len(by_id[uid]["rubric"]["facts"])
            check(type(grade["facts_hit"]) is int and 0 <= grade["facts_hit"] <= limit
                  and type(grade["critical_error"]) is bool and type(grade["source_supported"]) is bool,
                  "invalid review grade")
            scored[uid] = grade
    totals, paired = {}, {}
    for row in rows:
        key = row["phase"] + "/" + row["strategy"]
        stats = totals.setdefault(key, Counter())
        stats["attempted"] += 1
        score = scored.get(row["blind_id"])
        limit = len(row["rubric"]["facts"])
        if row["status"] == "failed":
            stats["execution_failed"] += 1
            succeed = False
        elif score is None:
            stats["review_pending"] += 1
            continue
        else:
            stats["reviewed_answers"] += 1
            stats["source_supported_answers"] += score["source_supported"]
            stats["fact_coverage_sum"] += score["facts_hit"] / limit
            succeed = score["facts_hit"] == limit and not score["critical_error"]
        stats["quality_success"] += succeed
        paired.setdefault((row["phase"], row["case"]["id"]), {})[row["strategy"]] = succeed
    pairs = {}
    formal_by_repo = {}
    repo_by_id = {row["case"]["id"]: row["case"]["repo"] for row in rows}
    for (phase, case_id), arms in paired.items():
        if set(arms) == {"auto", "always-agent"}:
            category = ("both_success" if arms["auto"] and arms["always-agent"] else
                        "auto_only" if arms["auto"] else "agent_only" if arms["always-agent"] else "both_failed")
            pairs.setdefault(phase, Counter())[category] += 1
            if phase in {"batch1", "batch2"}:
                pairs.setdefault("formal", Counter())[category] += 1
                formal_by_repo.setdefault(repo_by_id[case_id], []).append(int(arms["auto"]) - int(arms["always-agent"]))
    result = dict(notes="Single source reviewer; answer-level evidence support", groups=totals, pairs=pairs)
    n_pairs = sum(map(len, formal_by_repo.values()))
    if n_pairs == 24:
        rng = Random(20261225)
        values = sorted(sum(sum(rng.choices(repo, k=len(repo))) for repo in formal_by_repo.values()) / n_pairs
                        for _ in range(2000))
        result["formal_quality_delta"] = dict(pairs=n_pairs,
            auto_minus_agent=sum(map(sum, formal_by_repo.values())) / n_pairs,
            stratified_bootstrap_95=[values[49], values[1949]], resamples=2000)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--phase", nargs="+", default=["supplement", "batch1", "batch2"])
    parser.add_argument("--ids", nargs="*")
    parser.add_argument("mode", choices=("packets", "aggregate"))
    args = parser.parse_args()
    check(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,35}", args.run), "B05 run ID")
    home = B05 / args.run
    rows = samples(home, args.phase)
    print(json.dumps(packets(rows, args.ids) if args.mode == "packets" else aggregate(home, rows), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
