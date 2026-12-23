"""Prepare private review worksheets. No retrieval, model calls or candidate outputs."""
import argparse
import ast
from collections import defaultdict
import json
from pathlib import Path
import re
from b01_index import BASE, PLAN, check, sha, write_json


def source_catalog(root):
    files, definitions = {}, defaultdict(list)
    for path in sorted(root.rglob("*.py")):
        text = path.read_text(encoding="utf-8-sig")
        name = path.relative_to(root).as_posix()
        lines = text.split("\n")
        files[name] = (sha(path.read_bytes()), lines)
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                definitions[node.name].append((name, node.lineno, node.end_lineno))
    return files, definitions


def draft(reference, files, definitions):
    # Literal source citations are pointers to check, never ground truth.
    paths, unresolved, anchors = set(), set(), []
    for token, start, end in re.findall(
            r"(?<![\w./])([\w./-]+\.py)\b(?::(\d+)(?:[-–](\d+))?)?", reference):
        suffix = token.removeprefix("./")
        choices = [p for p in files if p == suffix or p.endswith("/"+suffix)]
        if len(choices) != 1:
            unresolved.add(token)
            continue
        name = choices[0]
        paths.add(name)
        if start:
            a, b = int(start), int(end or start)
            if 1 <= a <= b <= len(files[name][1]):
                anchors.append((name, a, b, None))
            else:
                unresolved.add(token+":"+start)
    names = set(re.findall(r"\b[A-Za-z_]\w{2,}\b", " ".join(re.findall(
        r"\x60([^\x60\n]{1,150})\x60", reference))))
    for symbol in sorted(names & definitions.keys()):
        matches = definitions[symbol]
        scoped = [m for m in matches if m[0] in paths]
        if len(scoped or matches) == 1:
            anchors.append((*(scoped or matches)[0], symbol))
    return dict(reference_paths=sorted(paths), unresolved=sorted(unresolved),
        candidates=[dict(path=p, symbol=s, start=a, end=b, file_sha256=files[p][0],
                    range_sha256=sha("\n".join(files[p][1][a-1:b]).encode()))
                    for p, a, b, s in dict.fromkeys(anchors)],
        required_facts=[], evidence_units=[], counterexamples=[], caveats=[],
        review_status="pending", adjudication=None)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", required=True)
    ap.add_argument("--sources", required=True)
    args = ap.parse_args()
    check(all(re.fullmatch("[a-z0-9][a-z0-9_-]{0,60}", x) for x in vars(args).values()), "run")
    out, raw = BASE/args.run, BASE/args.sources/"dataset"
    plan = json.loads(PLAN.read_bytes())
    inputs, score = out/"inference", out/"scoring"
    rows = [json.loads(line) for p in sorted(inputs.glob("*.jsonl")) for line in p.read_bytes().splitlines()]
    refs = json.loads((score/"references.json").read_bytes())
    by_id = {r["id"]: r for r in rows}
    answers = {a["id"]: a["reference"] for a in refs}
    check(len(rows) == len(by_id) == len(answers) == len(refs) == 88 and by_id.keys() == answers.keys(), "IDs")
    check({p.name for p in inputs.iterdir()} == {k+".jsonl" for k in plan["split_order"][:3]},
          "unexpected input files")
    for k in plan["split_order"][:3]:
        check(all(json.loads(line)["split"] == k for line in (inputs/(k+".jsonl")).read_bytes().splitlines()),
              "wrong split")
    worksheets, query_sizes = [], defaultdict(int)
    for rec in plan["repositories"]:
        name = rec["repo"].split("/")[-1]
        data = (raw/rec["path"]).read_bytes()
        check(sha_blob(data) == rec["blob_sha"], "blob")
        records = [json.loads(line) for line in data.splitlines()]
        check(max(len(r["question"]) for r in records) == rec["max_question_chars"], "length")
        files, defs = source_catalog(out/"build/source"/name)
        inventory = json.loads((out/"build"/(name+"-inventory.json")).read_bytes())
        check({k: v[0] for k, v in files.items()} == {k:v for k,v in inventory.items()
              if k.endswith(".py")}, "review source binding")
        for split, lines in rec["lines"].items():
            for i in lines:
                uid = f"{name}-{i:02}"
                if split == "reserve":
                    check(uid not in by_id, "reserve in inputs")
                    continue
                q, a = records[i-1]["question"], records[i-1]["answer"]
                check(by_id[uid] == dict(id=uid, question=q, repo=rec["repo"], split=split,
                      commit=rec["source_commit"]) and a == answers[uid], "input or reference mismatch")
                check(not any(v in q for v in answers.values()), "complete reference in input")
                query_sizes[split] += len(q)
                worksheets.append(dict(id=uid, commit=rec["source_commit"], **draft(a, files, defs)))
    check(len(worksheets) == 88, "worksheet count")
    sample = sorted(by_id, key=lambda uid: sha((plan["seed"]+"|review|"+uid).encode()))[:18]
    flags = [x["id"] for x in worksheets if x["unresolved"] or not x["candidates"]]
    write_json(score/"worksheets.json", worksheets)
    write_json(score/"review-queue.json", dict(random_sample=sample, flagged=flags,
        minimum_recheck=sorted(set(sample+flags)), replacements=[]))
    write_json(score/"audit.json", dict(paired=len(rows), exact_input_match=True,
        reserve_exported=0, full_reference_in_question=0, question_chars=dict(query_sizes),
        with_path=sum(bool(w["reference_paths"]) for w in worksheets),
        with_candidate=sum(bool(w["candidates"]) for w in worksheets),
        candidates=sum(len(w["candidates"]) for w in worksheets),
        unresolved_path_or_line=sum(bool(w["unresolved"]) for w in worksheets),
        flags=len(flags), random_review=len(sample), minimum_recheck=len(set(sample+flags)),
        human_reviewed=0, frozen_labels=0, replacements=0))


def sha_blob(data):
    from hashlib import sha1
    return sha1(b"blob %d\0" % len(data) + data).hexdigest()


if __name__ == "__main__":
    main()
