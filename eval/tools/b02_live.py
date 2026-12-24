"""Build bound vector artifacts and cache B02 queries under an explicit request cap."""
import argparse
from dataclasses import replace
import json
import re
import subprocess
from time import perf_counter

from b01_index import BASE, PLAN, ROOT, check, context, sha, write_json
from backend.app.config import EmbeddingSettings, load_environment
from backend.app.integrations.embedding import TencentEmbeddingProvider
from pycode.chunks import SnapshotBinding
from pycode.embedding import EmbeddingError, prepare_inputs
from pycode.retrieval_evidence import Query, RetrievalRequest
from pycode.retriever import retrieve
from pycode.semantic_index import SemanticIdentity, encode_vectors, file_hash, seal_artifact
from pycode.semantic_search import ReadOnlyVectorIndex

B01 = "20261223-offline-05"
B02 = ROOT/"tests/benchmarks/B02"
SMOKE = "如何决定是否自动提供预检响应，PROVIDE_AUTOMATIC_OPTIONS 有何作用？"


def read(path):
    return json.loads(path.read_bytes())


class RequestLedger:
    def __init__(self, directory, cap, provider):
        self.directory, self.cap, self.provider = directory, cap, provider
        self.last_failure = None
        directory.mkdir(exist_ok=True)

    def record_transport_status(self, response):
        if response.status_code < 400:
            return
        detail = {"http_status":response.status_code,"reason":"unspecified"}
        try:
            response.read()
            error = response.json().get("error",{})
            message = " ".join(str(error.get(k,"")) for k in ("code","type","message")).lower()
        except (ValueError,AttributeError):
            message = ""
        if any(x in message for x in ("moderation","content filter","safety","内容审核","敏感","内容安全")):
            detail["reason"] = "content_rejected"
        elif ("token" in message and any(x in message for x in ("limit","length","maximum","exceed","too long"))) or "长度超" in message:
            detail["reason"] = "token_or_length_limit"
        self.last_failure = detail

    def request(self, key, texts):
        began = self.directory/f"{key}.attempt.json"
        done = self.directory/f"{key}.usage.json"
        data = self.directory/f"{key}.vectors.json"
        digest = sha(json.dumps(texts, ensure_ascii=False).encode())
        if began.exists():
            check(read(began)["input_sha256"] == digest and done.is_file() and data.is_file(),
                  "previous attempt unresolved; stop without retrying")
            return read(data)
        check(sum(1 for _ in self.directory.glob("*.attempt.json")) < self.cap, "request cap")
        check(0 < len(texts) <= self.provider.settings.batch_size, "one API batch required")
        check(all(0 < len(t.strip()) and len(t) <= self.provider.settings.max_input_chars for t in texts),
              "invalid embedding input")
        write_json(began, dict(input_sha256=digest, count=len(texts)))
        self.last_failure = None
        start = perf_counter()
        try:
            result = self.provider.embed_documents(texts)
        except EmbeddingError as exc:
            write_json(self.directory/f"{key}.failure.json", dict(code=exc.code, transport=self.last_failure))
            raise
        elapsed = perf_counter()-start
        check(result.batch_sizes == (len(texts),), "provider batch size")
        usage = result.usage or {}
        if not usage.get("prompt_tokens") and not usage.get("total_tokens"):
            write_json(self.directory/f"{key}.failure.json", dict(code="provider_usage_missing"))
            raise ValueError("Provider usage missing; stopped before the next request")
        write_json(data, result.vectors)
        write_json(done, dict(usage=usage, seconds=elapsed))
        return result.vectors


def load_context(name, cfg):
    build = BASE/B01/"build"
    artifacts = build/"artifacts"/name
    meta = read(build/f"{name}.json")
    binding = SnapshotBinding(**meta["binding"])
    for filename, receipt in meta["artifacts"].items():
        check(file_hash(artifacts/filename) == receipt["sha256"], "B01 artifact hash")
    ctx = context(build/"source"/name, artifacts, binding, cfg)
    return ctx, artifacts


def build_index(directory, target, ctx, ledger, name):
    if (directory/"manifest.json").is_file():
        return
    segments = prepare_inputs(ctx.chunks, target.max_input_chars)
    batch_size = ledger.provider.settings.batch_size
    directory.mkdir(exist_ok=True)
    staging = directory/"vectors.pending"
    with staging.open("wb") as stream:
        for i, start in enumerate(range(0, len(segments), batch_size), 1):
            texts = [s.text for s in segments[start:start+batch_size]]
            vectors = ledger.request(f"{name}-doc-{i:03}", texts)
            stream.write(encode_vectors(vectors, target.dimension))
            if i == 1 or i % 20 == 0 or start+batch_size >= len(segments):
                print(name, "document batches", i, flush=True)
    staging.replace(directory/"vectors.f32")
    seal_artifact(directory, target, segments)


def query(ledger, key, text):
    from pycode.embedding import EmbeddingResult
    vectors = ledger.request(key, [text])
    p = ledger.provider
    return EmbeddingResult(p.provider, p.model, p.dimension, 1, vectors)


def main():
    import httpx
    from openai import OpenAI

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", required=True)
    ap.add_argument("--max-requests", type=int, required=True)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--build-only", action="store_true", help="Build document indices and run only the Flask smoke query")
    ap.add_argument("--repos", nargs="+", choices=("flask","pytest","sqlfluff","xarray"),
                    help="Continue independent repository builds without repeating a blocked repository")
    ap.add_argument("--flask-model", choices=("kinfra-text-embedding-0.6b","kinfra-text-embedding-4b"),
                    help="Evaluate a new Flask model using the first document batch as the live probe")
    args = ap.parse_args()
    check(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,60}", args.run), "run ID")
    check(args.live and 1 <= args.max_requests <= 711, "explicit live budget")
    if args.flask_model:
        check(args.repos == ["flask"] and not args.build_only, "Flask experiment must run only Flask")
    base = BASE/B01
    plan = read(PLAN)
    subprocess.run(["git","diff","--quiet",plan["pycode_reference"],"--","pycode","backend"],cwd=ROOT,check=True)
    out = B02/args.run/"live-vectors"
    subprocess.run(["git","check-ignore","-q",str(out/"run.json")],cwd=ROOT,check=True)
    cfg = read(base/"build/config.json")
    load_environment()
    settings = replace(EmbeddingSettings.from_environment(), max_retries=0)
    ignored_settings = {"max_retries","dimension"}
    if args.flask_model:
        check(settings.model == args.flask_model, "active model differs from requested Flask model")
        ignored_settings.add("model")
    check(settings.enabled and all(getattr(settings, key) == value for key,value in cfg["embedding"].items()
          if key not in ignored_settings), "active Embedding settings differ from B01")
    holdout = [json.loads(line) for line in (base/"inference/retrieval_test.jsonl").read_bytes().splitlines()]
    check(len(holdout) == len({r["id"] for r in holdout}) == 32
          and all(r["split"] == "retrieval_test" for r in holdout), "holdout IDs")
    public = read(ROOT/"eval/results/B01"/B01/"summary.json")
    repos = {r["name"]:r for r in public["repositories"]}
    if args.flask_model:
        repos = {"flask":repos["flask"]}
        holdout = [r for r in holdout if r["repo"] == "pallets/flask"]
        frozen = read(out.parent/"freeze-receipt.json")
        check(len(holdout) == 8 and frozen["input_ids"] == sorted(r["id"] for r in holdout)
              and sha((out.parent/"frozen-labels.json").read_bytes()) == frozen["labels_sha256"],
              "Flask frozen split")
        check(args.max_requests == repos["flask"]["batches"]+len(holdout), "Flask request budget")
    else:
        expected = sum(r["batches"] for r in repos.values())+len(holdout)+1
        check(expected == 711 and args.max_requests >= expected, "four-repository request budget")
    out.mkdir(parents=True, exist_ok=True)
    run = dict(request_cap=args.max_requests, reference=plan["pycode_reference"],
               model=settings.model, provider=settings.provider, automatic_retries=0,
               endpoint_sha256=sha(settings.base_url.rstrip("/").encode()))
    if args.flask_model:
        run.update(repositories=["flask"], validation="first_document_batch",
                   labels_sha256=frozen["labels_sha256"])
    if (out/"run.json").exists():
        check(read(out/"run.json") == run, "resume configuration changed")
    else:
        write_json(out/"run.json", run)

    http = httpx.Client(follow_redirects=False, trust_env=False)
    sdk = OpenAI(api_key=settings.api_key, base_url=settings.base_url, timeout=settings.timeout_seconds,
                 max_retries=0, http_client=http)
    provider = TencentEmbeddingProvider(settings, client=sdk)
    ledger = RequestLedger(out/"requests", args.max_requests, provider)
    http.event_hooks["response"].append(ledger.record_transport_status)
    try:
        for name, meta in repos.items():
            if args.repos and name not in args.repos:
                continue
            check(name == "flask" or (out/"smoke.json").is_file(), "validate Flask live first")
            ctx, artifacts = load_context(name, cfg)
            target = SemanticIdentity(ctx.binding, file_hash(artifacts/"chunks.json"), provider.provider,
                provider.model, provider.dimension, settings.max_input_chars, settings.base_url.rstrip("/"),
                ctx.chunks.schema_version)
            original_target = replace(target, model=cfg["embedding"]["model"],
                                      dimension=cfg["embedding"]["dimension"])
            check(target.binding.commit_sha == meta["commit"] and
                  original_target.fingerprint == meta["prospective_fingerprint"], "semantic binding")
            directory = out/name
            build_index(directory, target, ctx, ledger, name)
            index = ReadOnlyVectorIndex.load(directory, target, ctx.chunks)
            check(len(index.rows) == meta["segments"], "semantic row count")
            if args.flask_model:
                ready = dict(dimension=target.dimension, rows=len(index.rows), commit=target.binding.commit_sha,
                             fingerprint=target.fingerprint, model=target.model)
                ready_path = out/"index-ready.json"
                if ready_path.is_file():
                    check(read(ready_path) == ready, "existing readiness receipt")
                else:
                    write_json(ready_path, ready)
                print("Flask vector index verified.", flush=True)
            elif name == "flask" and not (out/"smoke.json").is_file():
                result = query(ledger, "flask-smoke", SMOKE)
                calls = []

                def smoke_query(text, limit):
                    check(text == SMOKE, "smoke query text")
                    calls.append(limit)
                    return index.search(result, limit)

                replay = retrieve(RetrievalRequest(Query(SMOKE,"general")), replace(ctx, vector_query=smoke_query))
                check(len(calls) == 1 and any(s.source == "vector" for i in replay.items for s in i.source_scores),
                      "Flask smoke did not select vector evidence")
                write_json(out/"smoke.json", dict(vector_attempted=1, vector_selected=True,
                           dimension=target.dimension, rows=len(index.rows), commit=target.binding.commit_sha,
                           fingerprint=target.fingerprint))
                print("Flask live search verified.", flush=True)
            if args.build_only:
                continue
            for case in holdout:
                if case["repo"].split("/")[-1] != name:
                    continue
                check(case["commit"] == target.binding.commit_sha, "query binding")
                result = query(ledger, case["id"], case["question"])
                check(index.search(result, ctx.vector_top_k).hits, "empty query smoke")
            print(name, "query vectors cached", flush=True)
    finally:
        provider.close()


if __name__ == "__main__":
    main()
