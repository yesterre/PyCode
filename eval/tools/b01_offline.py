"""Verify the pinned source QA data and exercise PyCode retrieval without network access."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import socket
import sys
from dataclasses import replace
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / "eval/protocol/PyCode_SWE-QA_抽样清单_v1.json"
sys.path.insert(0, str(ROOT))


def check(ok, label):
    if not ok:
        raise ValueError(label)


def write_json(path, data):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def split_cases(manifest, directory, out):
    from collections import Counter
    import difflib
    counts, stats, questions = Counter(), [], {}
    inputs, answers = [], []
    for rec in manifest["repositories"]:
        repo = rec["repo"]
        path = directory / rec["path"]
        check(path.resolve().is_relative_to(directory.resolve()), "data path escapes source")
        raw = path.read_bytes()
        blob = hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()
        check(blob == rec["blob_sha"], f"{repo} unexpected Git blob; use original LF bytes")
        rows = [json.loads(line) for line in raw.decode("utf-8").splitlines()]
        check(len(rows) == rec["rows"] == 48, "unexpected row count")
        def rank(i):
            return hashlib.sha256(f"{manifest['seed']}|{repo}|{i}".encode()).digest()
        order = sorted(range(1, 49), key=rank)
        splits = rec["lines"]
        names = ["development", "retrieval_test", "qa_test", "reserve"]
        check([len(splits[k]) for k in names] == [2, 8, 12, 26], "split sizes")
        check(sum((splits[k] for k in names), []) == order, "split order")
        for split in names:
            for i in splits[split]:
                row = rows[i - 1]
                q, a = row["question"], row["answer"]
                check(q.strip() and a.strip(), "empty question or answer")
                key = " ".join(q.casefold().split())
                check(key not in questions, "duplicate normalized question")
                uid = f"{repo.split('/')[-1]}-{i:02}"
                questions[key] = (uid, split)
                counts[split] += 1
                if split == "reserve":
                    continue
                inputs.append(dict(id=uid, repo=repo, commit=rec["source_commit"],
                                   question=q, split=split))
                answers.append(dict(id=uid, reference=a))
        stats.append(dict(repo=repo, git_blob=blob, rows=len(rows), verified=True))
    check(dict(counts) == dict(development=8, retrieval_test=32, qa_test=48, reserve=104), "counts")
    pairs = []
    for i, (a, (aid, sa)) in enumerate(questions.items()):
        for b, (bid, sb) in list(questions.items())[i+1:]:
            if sa != sb and "reserve" not in (sa,sb):
                score = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
                if score >= .85:
                    pairs.append([aid, bid, round(score, 3)])
    for folder in ["inference", "scoring"]:
        (out / folder).mkdir()
    for name in names[:3]:
        with (out / "inference" / (name+".jsonl")).open("x", encoding="utf-8") as f:
            for row in inputs:
                if row["split"] == name:
                    check(set(row) == {"id","repo","commit","question","split"}, "unexpected field")
                    f.write(json.dumps(row,ensure_ascii=False)+"\n")
    check({a["id"] for a in answers} == {q["id"] for q in inputs}, "ids")
    write_json(out / "scoring/references.json", answers)
    write_json(out / "scoring/review_pairs.json", pairs)
    return dict(sources=stats, counts=dict(counts), unique_normalized=len(questions),
                input_rows=len(inputs), scoring_rows=len(answers), near_duplicate_flags=len(pairs))


def probe(directory):
    from pycode.chunks import SnapshotBinding, build_chunk_index
    from pycode.engine import PyCodeEngine
    from pycode.graph_builder import build_code_graph
    from pycode.retrieval_evidence import RetrievalContext, RetrievalRequest, Query
    from pycode.retriever import retrieve
    from pycode.semantic_search import VectorHit, VectorResult, VectorUnavailable
    from pycode.prompt_builder import build_code_qa_prompt
    (directory/"logic.py").write_text("def target():\n    return 'needle'\n",encoding="utf-8")
    (directory/"main.py").write_text("from logic import target\nif __name__ == '__main__':\n    target()\n",encoding="utf-8")
    index = PyCodeEngine().build_index(directory,include_chunk_metadata=True)
    binding = SnapshotBinding("11111111-1111-4111-8111-111111111111",
                              "22222222-2222-4222-8222-222222222222","a"*40)
    chunks = build_chunk_index(index,binding)
    ctx = RetrievalContext.create(directory,index,build_code_graph(index),binding=binding,chunks=chunks)
    span = next(c.span for c in chunks.chunks if c.path=="logic.py")
    rows = []
    for case,query in [
            ("normal", Query("needle behavior")),
            ("exact", Query("target")),
            ("impact", Query("change logic.py","impact","logic.py")),
            ("outage", Query("needle behavior"))]:
        calls = []
        def fake(text, limit):
            calls.append(1)
            if case == "outage":
                raise VectorUnavailable("vector_provider_failed")
            return VectorResult(binding,(VectorHit("logic.py",span,0.9),))
        res = retrieve(RetrievalRequest(query),replace(ctx,retrieval_mode="hybrid",vector_query=fake))
        prompt = build_code_qa_prompt(res)
        selected = [item for item in res.items if any(s.source=="vector" for s in item.source_scores)]
        visible = any(item.snippet and item.snippet in prompt for item in selected)
        check(len(calls)==int(case in ("normal","outage")),case+" calls")
        check(visible==(case=="normal") and bool(selected)==visible,case+" vector selection")
        check("needle" in prompt and any(i.path=="logic.py" for i in res.items),case+" evidence")
        if case=="outage":
            check("vector_provider_failed" in res.diagnostics and res.status=="degraded","fallback")
        rows.append(dict(case=case, status=res.status, vector_attempted=bool(calls),
                         vector_returned=bool(calls) and case!="outage", vector_selected=bool(selected),
                         vector_in_rendered_fast_prompt=visible, diagnostics=list(res.diagnostics),
                         skip_reason={"exact":"exact_symbol","impact":"structured_impact"}.get(case)))
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset",type=Path,required=True,help="Root with Benchmark/*.jsonl")
    parser.add_argument("--run",required=True)
    args = parser.parse_args()
    import re
    check(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,60}",args.run),"unsafe run name")
    out = ROOT/"tests/benchmarks/B01"/args.run
    out.mkdir(parents=True,exist_ok=False)
    def block(*args,**kwargs):
        raise RuntimeError("offline probe forbids networks")
    socket.socket.connect = block
    socket.socket.connect_ex = block
    os.environ["PYTHON_DOTENV_DISABLED"]="1"
    for key in list(os.environ):
        if key.startswith(("OPENAI_", "PYCODE_EMBEDDING_")):
            del os.environ[key]
    manifest = json.loads(PLAN.read_text(encoding="utf-8"))
    qa = split_cases(manifest,args.dataset,out)
    from pycode.question import route_question
    routes = []
    for line in (out/"inference/development.jsonl").read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        initial = route_question(item["question"])
        routes.append(dict(id=item["id"], initial_strategy=initial.strategy,
                           intent=initial.intent, reasons=list(initial.reasons)))
    check(len(routes)==8, "development only")
    with TemporaryDirectory(dir=out) as d:
        probes = probe(Path(d))
    report = dict(phase="B01",run=args.run,python=platform.python_version(),
                  protocol_sha256=hashlib.sha256(PLAN.read_bytes().replace(b"\r\n",b"\n")).hexdigest(),
                  dataset_commit=manifest["benchmark_commit"],qa=qa,probes=probes,development_routes=routes,
                  model="none",vectors="fixture",database="none",target_repositories_indexed=0)
    write_json(out/"summary.json",report)
    print(json.dumps(report,ensure_ascii=False))


if __name__ == "__main__":
    main()
