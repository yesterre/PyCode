"""Recompute publishable aggregate results from the B02 private receipts on stdout."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
from statistics import median

from b01_index import ROOT, check
from scripts.benchmarks.f_t05_graph_resolution import recompute as graph_scores
from scripts.benchmarks.q_t03_evidence_quality import recompute as evidence_scores


def read(path):
    return json.loads(path.read_bytes())


def stats(values):
    values = list(values)
    return dict(n=len(values), minimum=min(values), median=median(values), maximum=max(values))


def build_stats(directory, meta):
    info = read(directory/"input.json")
    rows = [read(directory/str(i)/"sample.json") for i in range(6)]
    hashes = rows[0]["hashes"]
    check(all(r["parsed"] == info["files"] and r["hashes"] == hashes for r in rows),
          "inconsistent artifact or file count")
    check(info["commit"] == meta["commit"] and hashes["chunks.json"] == meta["chunks_sha256"],
          "B01 input binding")
    warm, *trials = rows
    return dict(**info, artifact_bytes=warm["artifact_bytes"], warmup_seconds=warm["seconds"],
                seconds=stats(r["seconds"] for r in trials),
                peak_rss_bytes=stats(r["peak_rss_bytes"] for r in trials),
                files_per_second=stats(info["files"]/r["seconds"] for r in trials),
                lines_per_second=stats(info["physical_lines"]/r["seconds"] for r in trials),
                stage_seconds={k:stats(r["stages"][k] for r in trials) for k in warm["stages"]})


def pycg_stats(rows):
    tp, fp, fn = (sum(len(r[k]) for r in rows) for k in ("tp","fp","fn"))
    excluded, omitted, failures = Counter(), Counter(), Counter()
    special = Counter()
    for row in rows:
        excluded.update(row["excluded"])
        omitted.update(row["omitted_sites"])
        if row["failure"]:
            failures[row["failure"]] += 1
        for kind in ("tp", "fn"):
            special[kind] += sum(bool(re.fullmatch(r"__\w+__", target.split(".")[-1]))
                                 for _, target in row[kind])
    return dict(cases=len(rows), failures=dict(failures), tp=tp, fp=fp, fn=fn,
                precision=tp/(tp+fp) if tp+fp else None, recall=tp/(tp+fn) if tp+fn else None,
                f1=2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None, excluded_truth=dict(excluded),
                omitted_prediction_sites=dict(omitted), special_method_truth=dict(special))


def summarize(run, b01):
    root = ROOT/"tests/benchmarks/B02"/run
    base = read(ROOT/"eval/results/B01"/b01/"summary.json")
    scores = {}
    for meta in base["repositories"]:
        name = meta["name"]
        build = build_stats(root/name, meta)
        reuse = [read(root/"reuse"/name/f"{i}.json") for i in range(1,6)]
        check(len({r["snapshot_id"] for r in reuse}) == 1 and
              all(r["commit"] == meta["commit"] and r["new_artifacts"] == 0 for r in reuse), "reuse")
        scores[name] = dict(build=build, reuse_seconds=stats(r["seconds"] for r in reuse),
                            added_artifacts=sum(r["new_artifacts"] for r in reuse))
    cases = read(root/"pycg/cases.json")
    check(len({r["case"] for r in cases}) == len(cases) == 696, "PyCG denominator")
    ft = read(root/"ft05.json")
    ft_scores = graph_scores(ft)
    check(ft_scores == ft["summaries"], "F-T05 recompute")
    qt = read(root/"qt03/results.json")
    qt_scores = evidence_scores(qt)
    check(qt_scores == qt["summaries"] and qt_scores["overall"]["questions"] == 40, "Q-T03 recompute")
    return dict(run=run, repositories=scores, pycg=dict(overall=pycg_stats(cases),
                by_category={k:pycg_stats([r for r in cases if r["group"] == k])
                             for k in sorted({r["group"] for r in cases})}),
                f_t05={k:dict(**{key:v[key] for key in ("labelled","unique_targets","must_stay_uncertain",
                       "correct_bindings","definite_bindings","wrong_bindings","recall","precision")},
                       uncertain_called_unique=sum(s["expected"] != "static" and s["actual"]["resolution"] == "static"
                       for s in ft["corpora"][k]["labelled_sites"])) for k,v in ft_scores.items()},
                q_t03={k:qt_scores["overall"][k] for k in ("questions","selected","fast_rendered",
                       "agent_rendered","evidence_address_validity","evidence_source_consistency")},
                external_retrieval_trials=0, paid_calls=0)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", required=True)
    ap.add_argument("--b01", default="20261223-offline-05")
    opts = ap.parse_args()
    check(all(re.fullmatch("[a-z0-9][a-z0-9_-]{0,60}", x) for x in vars(opts).values()), "run ID")
    print(json.dumps(summarize(opts.run, opts.b01), ensure_ascii=False, indent=2, allow_nan=False))
