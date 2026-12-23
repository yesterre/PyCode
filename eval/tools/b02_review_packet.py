"""Prepare a private evidence-review packet without invoking retrieval or a model."""
import argparse
import json
import re
import subprocess

from b01_index import BASE, ROOT, PLAN, check, sha, write_json


def read(path):
    return json.loads(path.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--b01", default="20261223-offline-05")
    args = parser.parse_args()
    check(all(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,60}", v) for v in vars(args).values()), "run ID")
    base = BASE/args.b01
    scoring = base/"scoring"
    out = ROOT/"tests/benchmarks/B02"/args.run/"evidence-review"
    subprocess.run(["git","check-ignore","-q",str(out/"worksheets.json")],cwd=ROOT,check=True)
    questions = [json.loads(line) for line in
                 (base/"inference/retrieval_test.jsonl").read_bytes().splitlines()]
    refs = {row["id"]:row["reference"] for row in read(scoring/"references.json")}
    worksheets = {row["id"]:row for row in read(scoring/"worksheets.json")}
    historical = read(scoring/"review-queue.json")
    plan = read(PLAN)
    expected = {f"{r['repo'].split('/')[-1]}-{i:02}": (r["repo"],r["source_commit"])
                for r in plan["repositories"] for i in r["lines"]["retrieval_test"]}
    check(len(questions) == len(expected) == 32 and {q["id"] for q in questions} == expected.keys(),
          "holdout manifest")
    sample = sorted(expected, key=lambda key: sha((plan["seed"]+"|review|"+key).encode()))[:7]
    flags = set(historical["flagged"]) & expected.keys()
    required_review = set(sample) | flags | (set(historical["minimum_recheck"]) & expected.keys())
    rows = []
    for q in questions:
        key = q["id"]
        w = worksheets[key]
        check(expected[key] == (q["repo"],q["commit"]) and q["commit"] == w["commit"]
              and q["split"] == "retrieval_test", "worksheet alignment")
        rows.append(q | w | dict(reference=refs[key], second_review_required=key in required_review))
    out.mkdir(parents=True)
    write_json(out/"worksheets.json", rows)
    write_json(out/"review-status.json", dict(questions=len(rows), supplemental_random_sample=sample,
               flags=sorted(flags), second_review_required=sorted(required_review), frozen=0))
    print(f"Prepared {len(rows)} worksheets, {len(required_review)} marked for second review, 0 frozen.")


if __name__ == "__main__":
    main()
