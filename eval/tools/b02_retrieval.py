"""Run the frozen B02 retrieval split without making any model or Embedding requests."""
import argparse
from collections import Counter
from dataclasses import replace
import json
import re
import socket
import subprocess
from time import perf_counter

from b01_index import BASE, PLAN, ROOT, block, check, sha, write_json
from b02_dev_retrieval import GROUPS
from b02_live import B01, B02, load_context, read
from pycode.chunks import SnapshotBinding
from pycode.embedding import EmbeddingResult
from pycode.hybrid_retrieval import fuse
from pycode.prompt_builder import build_code_qa_prompt
from pycode.retrieval_evidence import Query, RetrievalRequest, RetrievalResult, source_lines
from pycode.retriever import _lexical_candidates, _pack, retrieve
from pycode.semantic_index import SemanticIdentity
from pycode.semantic_search import ReadOnlyVectorIndex, VectorUnavailable


def cases():
    base = BASE/B01
    rows = [json.loads(line) for line in (base/"inference/retrieval_test.jsonl").read_bytes().splitlines()]
    plan = read(PLAN)
    expected = {f"{r['repo'].split('/')[-1]}-{i:02}": (r["repo"], r["source_commit"])
                for r in plan["repositories"] for i in r["lines"]["retrieval_test"]}
    check(len(rows) == len(expected) == 32 and
          all(r["split"] == "retrieval_test" for r in rows) and
          {r["id"]:(r["repo"],r["commit"]) for r in rows} == expected, "retrieval split")
    return rows


def freeze(out):
    draft = out/"annotation-draft.txt"
    review = read(out/"annotation-review.json")
    check(review["draft_sha256"] == sha(draft.read_bytes()), "draft changed after review")
    rows = cases()
    ids = {r["id"]:r for r in rows}
    check(set(review["second_review"]) <= ids.keys() and len(review["second_review"]) >= 7, "review scope")
    units = {key:[] for key in ids}
    sources = {}
    for row in draft.read_text(encoding="utf8").splitlines():
        key, path, span, fact = row.split("|",3)
        check(key in ids and bool(fact.strip()), "label ID or fact")
        repo = ids[key]["repo"].split("/")[-1]
        root = (BASE/B01/"build/source"/repo).resolve()
        file = (root/path).resolve()
        check(file.is_relative_to(root) and file.is_file(), "label source")
        if file not in sources:
            sources[file] = file.read_bytes()
        data = sources[file]
        lines = source_lines(data.decode("utf-8-sig").replace("\r\n","\n"))
        start, end = map(int,span.split("-"))
        check(1 <= start <= end <= len(lines) and any(line.strip() for line in lines[start-1:end]), "label bounds")
        units[key].append(dict(path=path,start=start,end=end,fact=fact,file_sha256=sha(data),
                               excerpt_sha256=sha("\n".join(lines[start-1:end]).encode())))
    check(all(units.values()) and all(len({(x["path"],x["start"],x["end"]) for x in ls}) == len(ls)
          for ls in units.values()), "empty or duplicate label group")
    write_json(out/"frozen-labels.json",dict(quality="codex_annotated_no_human_review",review=review,
               questions={k:dict(commit=ids[k]["commit"], units=v) for k,v in units.items()}))
    write_json(out/"freeze-receipt.json",dict(input_ids=sorted(ids),labels_sha256=sha((out/"frozen-labels.json").read_bytes()),
               questions=len(ids),units=sum(map(len,units.values())),reviewed_questions=len(review["second_review"])))
    print("Evidence frozen for provisional run:",len(ids),"questions,",sum(map(len,units.values())),"units.")


def freeze_flask_subset(out, baseline):
    original = read(baseline/"freeze-receipt.json")
    raw = baseline/"frozen-labels.json"
    check(sha(raw.read_bytes()) == original["labels_sha256"], "baseline labels changed")
    frozen = read(raw)
    subjects = {r["id"]:r["commit"] for r in cases() if r["repo"] == "pallets/flask"}
    labels = {k:v for k,v in frozen["questions"].items() if k in subjects}
    check(len(labels) == 8 and {k:v["commit"] for k,v in labels.items()} == subjects, "Flask split")
    out.mkdir(parents=True)
    write_json(out/"frozen-labels.json", dict(quality=frozen["quality"], questions=labels))
    write_json(out/"freeze-receipt.json", dict(input_ids=sorted(labels),
               labels_sha256=sha((out/"frozen-labels.json").read_bytes()),
               source_labels_sha256=original["labels_sha256"], questions=len(labels),
               units=sum(len(v["units"]) for v in labels.values()),
               reviewed_questions=len(subjects.keys() & set(frozen["review"]["second_review"]))))
    print("Copied 8 frozen Flask labels from the baseline.", flush=True)


def reference(item):
    return {k:getattr(item,k) for k in ("commit_sha","path","start_line","end_line","coverage")}


def deduplicate(items):
    seen = set()
    for item in items:
        key = (item.path,item.start_line,item.end_line)
        if key not in seen:
            seen.add(key)
            yield item


def render(result, candidates, context):
    started = perf_counter()
    prompt = build_code_qa_prompt(result)
    elapsed = (perf_counter()-started)*1000
    sources = dict(context.sources)
    rendered = []
    for item in result.items:
        check(item.commit_sha == context.binding.commit_sha, "result binding")
        if item.snippet and item.start_line is not None and item.end_line is not None:
            lines = source_lines(sources[item.path])
            expected = "\n".join(f"{n}: {lines[n-1]}" for n in range(item.start_line,item.end_line+1))
            check(item.snippet in prompt and item.snippet == expected, "rendered evidence")
            rendered.append(reference(item))
    return dict(top=[reference(i) for i in list(deduplicate(candidates))[:6]],
                rendered=rendered,status=result.status,diagnostics=result.diagnostics,
                duration_ms=result.duration_ms,render_ms=elapsed,prompt_bytes=len(prompt.encode()),
                projected_input_upper_bound=result.pack.estimated_tokens,
                selected_sources=dict(Counter(s.source for i in result.items for s in i.source_scores)),
                graph_stats=result.graph_stats)


def evaluate_case(case, ctx, index, receipts):
    q = case["question"]
    check(case["commit"] == ctx.binding.commit_sha, "source binding")
    t = perf_counter()
    lexical = _lexical_candidates(q, ctx)
    lexical_ms = (perf_counter()-t)*1000
    vector, response, vector_ms, request_ms = [], None, None, None
    if index is not None:
        vector_data = read(receipts/f"{case['id']}.vectors.json")
        provider = index.target
        begin = read(receipts/f"{case['id']}.attempt.json")
        check(begin["input_sha256"] == sha(json.dumps([q],ensure_ascii=False).encode()), "query cache binding")
        request_ms = read(receipts/f"{case['id']}.usage.json")["seconds"]*1000
        t = perf_counter()
        response = index.search(EmbeddingResult(provider.provider,provider.model,provider.dimension,1,vector_data),
                                ctx.vector_top_k)
        vector_ms = (perf_counter()-t)*1000
        vector = [(h.path,"vector","cosine_max_over_definition_segments",h.score,
                   h.span if h.span.symbol_kind != "module" else None,"definition") for h in response.hits]
        check(response.binding == ctx.binding and bool(vector), "cached vector search")
    groups = {}
    for group, (kw, vec, graph) in GROUPS.items():
        if vec and response is None:
            continue
        chosen = ctx if graph else replace(ctx,graph=None)
        t = perf_counter()
        items, stats = fuse(lexical if kw else [], vector if vec else [], chosen)
        diagnostics = tuple(code for key,code in (("limited","graph_expansion_limited"),
            ("unknown_relations","graph_relations_unknown")) if stats and stats[key])
        initial = RetrievalResult(q,"general",items,ctx.binding,
                    "degraded" if diagnostics else "ok" if items else "empty",
                    diagnostics,mode="hybrid",graph_stats=stats)
        result = _pack(initial,chosen,6,t)
        groups[group] = render(result,items,chosen)
        check((stats is not None) == graph, "graph isolation")

    attempted = []

    def vector_query(text, limit):
        check(text == q and limit == ctx.vector_top_k,"replay request")
        attempted.append(limit)
        if response is None:
            raise VectorUnavailable("vector_artifact_unavailable")
        return response

    production = retrieve(RetrievalRequest(Query(q)),replace(ctx,vector_query=vector_query))
    exact = next((item[1] for item in lexical if item[1] in {"exact_path","exact_symbol"}),None)
    skip = None if attempted else {"entry":"structured","onboard":"structured"}.get(production.intent,exact)
    if not attempted and skip is None:
        skip = "structured_other"
    return dict(id=case["id"],commit=case["commit"],groups=groups,
                shared_candidate_ms=dict(lexical=lexical_ms,cosine=vector_ms,embedding_request=request_ms),
                replay=render(production,production.items,ctx) |
                dict(vector_attempted=bool(attempted),intent=production.intent,skip_reason=skip))


def run(out, live):
    rows = cases()
    lock = read(out/"freeze-receipt.json")
    if "source_labels_sha256" in lock:
        rows = [r for r in rows if r["repo"] == "pallets/flask"]
    check(lock["input_ids"] == sorted(r["id"] for r in rows), "freeze receipt split")
    cfg = read(BASE/B01/"build/config.json")
    dest = out/("retrieval-live" if live else "retrieval-offline")
    dest.mkdir()
    vectors = out/"live-vectors"
    if live:
        check((vectors/"smoke.json").is_file() or (vectors/"index-ready.json").is_file(), "live readiness receipt")
    for name in sorted({r["repo"].split("/")[-1] for r in rows}):
        ctx, _ = load_context(name,cfg)
        if live and (vectors/name/"manifest.json").is_file() and any(
                (vectors/"requests"/f"{r['id']}.usage.json").is_file()
                for r in rows if r["repo"].split("/")[-1] == name):
            params = read(vectors/name/"manifest.json")["identity"]
            params["binding"] = SnapshotBinding(**params["binding"])
            index = ReadOnlyVectorIndex.load(vectors/name,SemanticIdentity(**params),ctx.chunks)
        else:
            index = None
        receipts = vectors/"requests"
        result = [evaluate_case(row,ctx,index if (receipts/f"{row['id']}.usage.json").is_file() else None,
                                receipts) for row in rows if row["repo"].split("/")[-1] == name]
        write_json(dest/f"{name}.json",dict(rows=result,freeze_sha256=lock["labels_sha256"], live_vectors=index is not None))
        print(name,len(result),flush=True)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run",required=True)
    ap.add_argument("--flask-subset-of", help="Reuse eight frozen labels from this four-repository run")
    ap.add_argument("stage",choices=("freeze","offline","live-cache"))
    args=ap.parse_args()
    check(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,60}",args.run),"run ID")
    subprocess.run(["git","diff","--quiet",read(PLAN)["pycode_reference"],"--","pycode","backend"],
                   cwd=ROOT,check=True)
    out=B02/args.run
    subprocess.run(["git","check-ignore","-q",str(out/"check.json")],cwd=ROOT,check=True)
    socket.socket.connect=socket.socket.connect_ex=block
    if args.stage=="freeze":
        if args.flask_subset_of:
            check(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,60}",args.flask_subset_of), "source run ID")
            freeze_flask_subset(out,B02/args.flask_subset_of)
        else:
            freeze(out)
    else:
        run(out,args.stage=="live-cache")


if __name__=="__main__":
    main()
