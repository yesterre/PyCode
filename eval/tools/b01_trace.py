"""Offline, unscored Fast-path trace on a real tree with an isolated fake index."""
import argparse
from dataclasses import replace
import json
import os
import re
import socket
import sys

from b01_index import BASE, ROOT, block, check, context, sha, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--repo", choices=("flask", "sqlfluff"), default="flask")
    args = parser.parse_args()
    run, repo = args.run, args.repo
    check(re.fullmatch("[a-z0-9][a-z0-9_-]{0,60}", run), "run name")
    socket.socket.connect = socket.socket.connect_ex = block
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    sys.path.insert(1, str(ROOT/"tests"))
    from fake_embedding import FakeEmbeddingProvider
    from pycode.chunks import SnapshotBinding
    from pycode.embedding import prepare_inputs
    from pycode.engine import PyCodeEngine
    from pycode.semantic_index import SemanticIdentity, file_hash, encode_vectors, seal_artifact
    from pycode.semantic_search import ReadOnlyVectorIndex, VectorUnavailable
    from pycode.retriever import _lexical_candidates

    out = BASE/run
    base = out/"build"
    dest = out/("mock-"+repo)
    dest.mkdir()
    cfg = json.loads((base/"config.json").read_bytes())
    binding = SnapshotBinding(**json.loads((base/(repo+".json")).read_bytes())["binding"])
    artifacts = base/"artifacts"/repo
    ctx = context(base/"source"/repo, artifacts, binding, cfg)
    provider = FakeEmbeddingProvider()
    batch = cfg["embedding"]["batch_size"]
    target = SemanticIdentity(binding, file_hash(artifacts/"chunks.json"), provider.provider,
        provider.model, provider.dimension, cfg["embedding"]["max_input_chars"])
    segments = prepare_inputs(ctx.chunks, target.max_input_chars)
    with (dest/"vectors.f32").open("xb") as f:
        for i in range(0, len(segments), batch):
            result = provider.embed_documents([s.text for s in segments[i:i+batch]])
            f.write(encode_vectors(result.vectors, provider.dimension))
    seal_artifact(dest, target, segments)
    vector = ReadOnlyVectorIndex.load(dest, target, ctx.chunks)
    docs = len(provider.calls)
    development = [json.loads(x) for x in (out/"inference/development.jsonl").read_bytes().splitlines()]
    queries = [(d["id"], d["question"], "general", None)
               for d in development if d["repo"].split("/")[-1] == repo]
    if repo == "flask":
        natural = "如何决定是否自动提供预检响应，PROVIDE_AUTOMATIC_OPTIONS 有何作用？"
        queries += [("natural", natural, "general", None), ("exact", "locate_app", "general", None),
                    ("impact", "change src/flask/cli.py", "impact", "src/flask/cli.py")]
    else:
        natural = next(q[1] for q in queries if q[0] == "sqlfluff-40")
    queries += [("outage", natural, "general", None), ("restored", natural, "general", None)]
    records = []
    for case, text, intent, path in queries:
        calls, hits, prompts = [], [], []

        def query(q, k):
            calls.append(k)
            if case == "outage":
                raise VectorUnavailable("vector_provider_failed")
            value = vector.search(provider.embed_query(q), k)
            hits.extend(value.hits)
            return value

        class Stub:
            def generate(self, prompt):
                prompts.append(prompt)
                return "fixture"

        answer = PyCodeEngine().answer_question(ctx.root, text, decision=dict(intent=intent, target=path),
            retrieval_context=replace(ctx, vector_query=query), llm_client=Stub())
        res = answer.retrieval
        exact = sorted({s[4].symbol_name for s in _lexical_candidates(text, ctx) if s[1] == "exact_symbol"})
        selected = [i for i in res.items if any(s.source == "vector" for s in i.source_scores)]
        visible = [i for i in selected if i.snippet and i.snippet in prompts[0]]
        check(len(prompts) == 1 and all(i.commit_sha == binding.commit_sha for i in res.items), "binding")
        row = dict(case=case, status=res.status, fast_stop=answer.stop_reason, vector_attempted=len(calls),
            vector_returned=len(hits), vector_selected=len(selected), vector_in_context=len(visible),
            skip_reason=None if calls else ("structured_impact" if path else "exact_symbol" if exact else "other"),
            fallback_code=next((s for s in res.diagnostics if s.startswith("vector_")), None),
            diagnostics=list(res.diagnostics), selected=len(res.items),
            channels=sorted({s.source for i in res.items for s in i.source_scores}),
            prompt_sha256=sha(prompts[0].encode()), paid_calls=0, usage=None)
        write_json(dest/(case+".json"), dict(row=row, exact_symbols=exact,
            evidence=[i.reference() for i in res.items], binding=vars(binding)))
        records.append(row)
    write_json(dest/"trace.json", dict(index_fingerprint=target.fingerprint, dimension=target.dimension,
               document_batches=docs, vectors=len(vector.rows), query_calls=len(provider.calls)-docs,
               records=records))


if __name__ == "__main__":
    main()
