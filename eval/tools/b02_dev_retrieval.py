"""Exercise the B02 channel matrix on development questions with fake vectors."""
import argparse
from collections import Counter
from dataclasses import replace
import json
import os
import re
import socket
import subprocess
import sys
from time import perf_counter

from b01_index import BASE, PLAN, ROOT, block, check, context, sha, write_json
from pycode.chunks import SnapshotBinding
from pycode.embedding import prepare_inputs
from pycode.hybrid_retrieval import fuse
from pycode.prompt_builder import build_code_qa_prompt
from pycode.retrieval_evidence import Query, RetrievalRequest, RetrievalResult
from pycode.retriever import _lexical_candidates, _pack, retrieve
from pycode.semantic_index import SemanticIdentity, encode_vectors, file_hash, seal_artifact
from pycode.semantic_search import ReadOnlyVectorIndex

GROUPS = {"A": (True, False, False), "B": (False, True, False),
          "C": (True, False, True), "D": (True, True, False), "E": (True, True, True)}


def fixture_index(dest, ctx, artifacts, embedding, provider):
    dest.mkdir()
    identity = SemanticIdentity(ctx.binding, file_hash(artifacts/"chunks.json"), provider.provider,
                                provider.model, provider.dimension, embedding["max_input_chars"])
    segments = prepare_inputs(ctx.chunks, identity.max_input_chars)
    size = embedding["batch_size"]
    with (dest/"vectors.f32").open("xb") as stream:
        for start in range(0, len(segments), size):
            vectors = provider.embed_documents([s.text for s in segments[start:start+size]]).vectors
            stream.write(encode_vectors(vectors, provider.dimension))
    seal_artifact(dest, identity, segments)
    return ReadOnlyVectorIndex.load(dest, identity, ctx.chunks)


def receipt(result):
    prompt = build_code_qa_prompt(result)
    check(len(result.items) <= 6 and all(i.commit_sha == result.binding.commit_sha
          and (not i.snippet or i.snippet in prompt) for i in result.items), "rendered source or binding")
    return dict(evidence=[i.reference() for i in result.items], status=result.status,
                diagnostics=result.diagnostics, graph_stats=result.graph_stats,
                duration_ms=result.duration_ms, prompt_bytes=len(prompt.encode()),
                prompt_sha256=sha(prompt.encode()), budget=result.pack.summary())


def compare(case, ctx, index, provider):
    question = case["question"]
    check(case["commit"] == ctx.binding.commit_sha and case["split"] == "development", "split or commit")
    lexical = _lexical_candidates(question, ctx)
    before = len(provider.calls)
    query_vector = provider.embed_query(question)
    response = index.search(query_vector, ctx.vector_top_k)
    check(response.binding == ctx.binding and response.hits, "fake vector search")
    vector = [(h.path, "vector", "cosine_max_over_definition_segments", h.score,
               h.span if h.span.symbol_kind != "module" else None, "definition") for h in response.hits]
    without_graph = replace(ctx, graph=None)
    groups = {}
    for group, (has_keyword, has_vector, has_graph) in GROUPS.items():
        branch = ctx if has_graph else without_graph
        start = perf_counter()
        items, stats = fuse(lexical if has_keyword else [], vector if has_vector else [], branch)
        diagnostics = tuple(code for key, code in (("limited", "graph_expansion_limited"),
                            ("unknown_relations", "graph_relations_unknown")) if stats and stats[key])
        status = "degraded" if diagnostics else "ok" if items else "empty"
        result = RetrievalResult(question, "general", items, ctx.binding, status, diagnostics,
                                 mode="hybrid", graph_stats=stats)
        result = _pack(result, branch, 6, start)
        sources = Counter(s.source for i in result.items for s in i.source_scores)
        check((stats is not None) == has_graph and (has_vector or not sources["vector"])
              and (has_keyword or not sources["keyword"]) and (has_graph or not sources["graph"]), "channel mix")
        groups[group] = receipt(result) | dict(selected_sources=dict(sources))
    attempted = []

    def replay_vector(text, limit):
        check(text == question and limit == ctx.vector_top_k, "replay query")
        attempted.append(limit)
        return response

    replay = retrieve(RetrievalRequest(Query(question)), replace(ctx, vector_query=replay_vector))
    check(len(provider.calls) == before+1, "query vector was recomputed")
    return dict(case=case["id"], groups=groups, replay=receipt(replay) |
                dict(vector_attempted=bool(attempted), intent=replay.intent))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", required=True)
    ap.add_argument("--b01", default="20261223-offline-05")
    args = ap.parse_args()
    check(all(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,60}", s) for s in vars(args).values()), "run ID")
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    socket.socket.connect = socket.socket.connect_ex = block
    sys.path.insert(1, str(ROOT/"tests"))
    from fake_embedding import FakeEmbeddingProvider

    version = json.loads(PLAN.read_bytes())["pycode_reference"]
    subprocess.run(["git","diff","--quiet",version,"--","pycode","backend"],cwd=ROOT,check=True)
    out = ROOT/"tests/benchmarks/B02"/args.run/"dev-retrieval"
    subprocess.run(["git","check-ignore","-q",str(out/"receipt.json")],cwd=ROOT,check=True)
    base = BASE/args.b01
    cases = [json.loads(row) for row in (base/"inference/development.jsonl").read_bytes().splitlines()]
    check(len(cases) == len({r["id"] for r in cases}) == 8 and
          all(r["split"] == "development" for r in cases), "development inputs")
    build = base/"build"
    cfg = json.loads((build/"config.json").read_bytes())
    out.mkdir(parents=True)
    repos = Counter(r["repo"].split("/")[-1] for r in cases)
    check(len(repos) == 4 and set(repos.values()) == {2}, "development distribution")
    for repo in sorted(repos):
        artifacts = build/"artifacts"/repo
        binding = SnapshotBinding(**json.loads((build/(repo+".json")).read_bytes())["binding"])
        ctx = context(build/"source"/repo, artifacts, binding, cfg)
        provider = FakeEmbeddingProvider()
        index = fixture_index(out/repo, ctx, artifacts, cfg["embedding"], provider)
        rows = [compare(case, ctx, index, provider) for case in cases if case["repo"].endswith("/"+repo)]
        write_json(out/repo/"trace.json", dict(vector_mode="fake", paid_calls=0, rows=rows))
        print(repo, len(rows), flush=True)


if __name__ == "__main__":
    main()
