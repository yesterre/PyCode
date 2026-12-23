"""Single offline compatibility build per pinned tree. Run after b01_offline.py."""
import argparse
import ast
from dataclasses import asdict, replace
import hashlib
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from time import perf_counter
import traceback
from types import SimpleNamespace
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

from b01_offline import ROOT, PLAN, check, write_json

BASE = ROOT / "tests/benchmarks/B01"


def block(*args, **kwargs):
    raise RuntimeError("Offline only")


def config(env):
    from backend.app.config import (EmbeddingSettings, RetrievalSettings,
                                    AdmissionSettings, LLMTransportSettings)
    from backend.app.integrations.embedding import MODEL_DIMENSIONS
    from pycode.agent.budget import ExecutionLimits
    with patch.dict(os.environ, {k: v for k, v in env.items() if v is not None}, clear=True):
        os.environ["PYTHON_DOTENV_DISABLED"] = "1"
        settings = EmbeddingSettings.from_environment()
        embedding = {k: getattr(settings, k) for k in (
            "enabled", "provider", "model", "batch_size", "max_input_chars",
            "timeout_seconds", "max_retries")}
        embedding["dimension"] = MODEL_DIMENSIONS[settings.model]
        values = dict(embedding=embedding, retrieval=asdict(RetrievalSettings.from_environment()),
                      limits=asdict(ExecutionLimits.from_environment()),
                      admission=asdict(AdmissionSettings.from_environment()),
                      llm_retries=LLMTransportSettings.from_environment().max_retries)
        return values, settings.base_url.rstrip("/")


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def sha(data):
    return hashlib.sha256(data).hexdigest()


def export(repo, commit, folder, python_only):
    """Use raw blobs to avoid checkout hooks, filters, CRLF conversion and .git."""
    from backend.app.infrastructure.repositories import GitRepositorySource
    tree = git(repo, "ls-tree", "-rz", commit)
    GitRepositorySource._validate_tree(tree)
    entries = {}
    for row in tree.rstrip(b"\0").split(b"\0"):
        header, raw = row.split(b"\t", 1)
        path = raw.decode()
        if python_only and not path.endswith(".py"):
            continue
        check("\\" not in path and all(p.lower() != ".git" and not p.endswith((" ", "."))
              and not Path(p).is_reserved() for p in path.split("/")), "unsafe name")
        entries[path] = header.split()[2]
    folder.mkdir(parents=True)
    inventory = {}
    with subprocess.Popen(["git", "-C", str(repo), "cat-file", "--batch"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        for name, oid in entries.items():
            dest = folder / name
            check(dest.resolve().is_relative_to(folder.resolve()), "outside worktree")
            proc.stdin.write(oid + b"\n")
            proc.stdin.flush()
            actual, kind, size = proc.stdout.readline().split()
            data = proc.stdout.read(int(size))
            check(proc.stdout.read(1) == b"\n" and kind == b"blob" and actual == oid and
                  hashlib.sha1(b"blob " + size + b"\0" + data).hexdigest().encode() == oid, "blob")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as stream:
                stream.write(data)
            dest.chmod(0o444)
            inventory[name] = sha(data)
        proc.stdin.close()
        check(proc.wait() == 0, "cat-file")
    verify(folder, inventory)
    return inventory


def verify(root, inventory):
    actual = {p.relative_to(root).as_posix(): sha(p.read_bytes())
              for p in root.rglob("*") if p.is_file()}
    check(actual == inventory, "worktree differs from Git blobs")


def context(root, artifacts, binding, cfg):
    from pycode.storage import load_index, load_graph
    from pycode.chunks import load_chunk_index
    from pycode.retrieval_evidence import RetrievalContext
    ctx = RetrievalContext.create(root, load_index(artifacts/"index.json"),
        load_graph(artifacts/"graph.json"), binding=binding,
        chunks=load_chunk_index(artifacts/"chunks.json", binding))
    check(not ctx.diagnostics and all((root/p).read_text(encoding="utf-8-sig") == text
                                     for p, text in ctx.sources), "source readback")
    opts = cfg["retrieval"].copy()
    return replace(ctx, retrieval_mode=opts.pop("mode"), **opts)


def build(name, repo, commit, dest, cfg, endpoint, expected=None):
    from pycode.engine import PyCodeEngine
    from pycode.scanner import IGNORED_DIRS, scan_python_files
    from pycode.chunks import SnapshotBinding
    from pycode.embedding import prepare_inputs
    from pycode.semantic_index import SemanticIdentity, file_hash
    folder, artifacts = dest/"source"/name, dest/"artifacts"/name
    local = expected is None
    check(git(repo, "rev-parse", "HEAD" if local else "FETCH_HEAD").decode().strip() == commit, "SHA")
    inventory = export(repo, commit, folder, local)
    write_json(dest/(name+"-inventory.json"), inventory)
    files = scan_python_files(folder)
    eligible = {p for p in inventory if p.endswith(".py") and not IGNORED_DIRS.intersection(Path(p).parts)}
    check({p.relative_to(folder).as_posix() for p in files} == eligible, "scanner inventory")
    check(local or len(files) == expected, "Python tree count")
    errors = []
    for p in files:
        try:
            ast.parse(p.read_text(encoding="utf-8-sig"))
        except (SyntaxError, UnicodeError) as e:
            errors.append([p.relative_to(folder).as_posix(), type(e).__name__, getattr(e, "lineno", None)])
    write_json(dest/(name+"-errors.json"), errors)
    binding = SnapshotBinding(str(uuid5(NAMESPACE_URL, "b01/"+name)),
                              str(uuid5(NAMESPACE_URL, "b01/"+commit)), commit)
    t = perf_counter()
    PyCodeEngine().index(folder, artifacts/"index.json", graph_output_path=artifacts/"graph.json",
                         chunk_output_path=artifacts/"chunks.json", binding=binding)
    seconds = round(perf_counter()-t, 3)
    ctx = context(folder, artifacts, binding, cfg)
    check(not errors and len(ctx.index.files) == len(files), "parse count")
    verify(folder, inventory)
    info = dict(name=name, commit=commit, tree=git(repo, "rev-parse", commit+"^{tree}").decode().strip(),
        files=len(inventory), inventory_sha256=sha(json.dumps(inventory, sort_keys=True,
            separators=(",", ":")).encode()), python_files=len(files), parsed=len(ctx.index.files),
        symlinks=0, submodules=0, parse_errors=len(errors), engine_seconds=seconds,
        graph_schema=ctx.graph.schema_version, chunks=len(ctx.chunks.chunks),
        artifacts={p.name: dict(bytes=p.stat().st_size, sha256=file_hash(p)) for p in artifacts.glob("*.json")},
        status="validated", binding=asdict(binding))
    if not local:
        e = cfg["embedding"]
        seg = prepare_inputs(ctx.chunks, e["max_input_chars"])
        identity = SemanticIdentity(binding, file_hash(artifacts/"chunks.json"), e["provider"],
            e["model"], e["dimension"], e["max_input_chars"], endpoint, ctx.chunks.schema_version)
        check({s.chunk_id for s in seg} == {c.id for c in ctx.chunks.chunks}
              and max(len(s.text) for s in seg) <= e["max_input_chars"], "segments")
        info.update(segments=len(seg), batches=math.ceil(len(seg)/e["batch_size"]),
            input_chars=sum(len(s.text) for s in seg), utf8_bytes=sum(len(s.text.encode()) for s in seg),
            prospective_fingerprint=identity.fingerprint)
        write_json(dest/(name+"-segments.json"), [s.metadata() | {"chars": len(s.text),
                   "bytes": len(s.text.encode())} for s in seg])
    else:
        from pycode.question import route_question, prepare_question
        from backend.app.core.run_metadata import question_metadata, preflight_execution
        snapshot = SimpleNamespace(project_id=binding.project_id, id=binding.snapshot_id, commit_sha=commit)
        info["fast"] = []
        for case, question in [("entry", "项目的入口在哪里？"), ("file", "请解释 pycode/parser.py")]:
            decision = route_question(question)
            execution = question_metadata(snapshot, decision, None)[1]
            pre = prepare_question(question, execution, replace(ctx, vector_query=block))
            final = preflight_execution(execution, pre.summary())
            info["fast"].append(dict(case=case, initial=decision.strategy, final=final["strategy"],
                                     **pre.summary()))
    return info


def main():
    from dotenv import dotenv_values
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--sources", required=True)
    args = parser.parse_args()
    check(all(re.fullmatch("[a-z0-9][a-z0-9_-]{0,60}", x) for x in vars(args).values()), "run name")
    src, out = BASE/args.sources, BASE/args.run
    check((out/"summary.json").is_file(), "run b01_offline first")
    dest = out/"build"
    dest.mkdir()
    socket.socket.connect = socket.socket.connect_ex = block
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    env = dotenv_values(ROOT/".env")
    cfg, endpoint = config(env)
    cfg["shell_matches_dotenv"] = config({**env, **os.environ}) == (cfg, endpoint)
    write_json(dest/"config.json", cfg)
    del env
    plan = json.loads(PLAN.read_bytes())
    dc = plan["benchmark_commit"]
    check(git(src/"dataset", "rev-parse", "FETCH_HEAD").decode().strip() == dc, "dataset SHA")
    mapping = dict(line.split()[:2] for line in git(src/"dataset", "show", dc+":repo_commit.txt")
                   .decode().splitlines() if line.startswith("https://github.com/"))
    jobs = []
    for r in plan["repositories"]:
        name = r["repo"].split("/")[-1]
        check(r["source_commit"].startswith(mapping["https://github.com/"+r["repo"]]), "mapping")
        check(git(src/"dataset", "show", dc+":"+r["path"]) == (src/"dataset"/r["path"]).read_bytes(),
              "JSONL differs from upstream")
        jobs.append((name, src/name, r["source_commit"], r["python_paths"]))
    jobs.append(("pycode", ROOT, plan["pycode_reference"], None))
    failed = []
    for name, repo, commit, n in jobs:
        target = dest if n is not None else out/"smoke"
        if n is None:
            target.mkdir()
        try:
            result = build(name, repo, commit, target, cfg, endpoint, n)
        except Exception as e:
            traceback.print_exc()
            failed.append(name)
            result = dict(name=name, status="failed", error=type(e).__name__)
        write_json(target/(name+".json"), result)
        print(name, result["status"], flush=True)
    check(not failed, "failed builds: " + ", ".join(failed))


if __name__ == "__main__":
    main()
