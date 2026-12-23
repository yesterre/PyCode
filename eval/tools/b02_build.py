"""Measure the production static engine on the four verified B01 source trees."""
import argparse
from contextlib import ExitStack
import ctypes
from functools import wraps
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from time import perf_counter
from unittest.mock import patch

from b01_index import BASE, PLAN, ROOT, check, sha, verify, write_json


def peak_rss():
    if os.name != "nt":
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (key, ctypes.c_size_t) for key in ("peak", "current", "peak_paged", "paged",
                                               "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")]

    counts = Counters()
    counts.cb = ctypes.sizeof(counts)
    handle = wintypes.HANDLE(-1)  # Windows pseudo-handle for the current process
    if not ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counts), counts.cb):
        raise ctypes.WinError()
    return counts.peak


def timed(function, results, key):
    @wraps(function)
    def measure(*args, **kwargs):
        start = perf_counter()
        try:
            return function(*args, **kwargs)
        finally:
            results[key] += perf_counter() - start
    return measure


def measure(source, dest, meta):
    import pycode.engine as engine
    from pycode.chunks import SnapshotBinding

    dest.mkdir(parents=True)
    stages = dict(scan_parse=0., graph=0., chunks=0., persist=0.)
    with ExitStack() as hooks:
        for name, key in (("build_code_graph", "graph"), ("build_chunk_index", "chunks"),
                          ("save_index", "persist"), ("save_chunk_index", "persist"), ("save_graph", "persist")):
            hooks.enter_context(patch.object(engine, name, timed(getattr(engine, name), stages, key)))
        api = engine.PyCodeEngine()
        hooks.enter_context(patch.object(api, "build_index", timed(api.build_index, stages, "scan_parse")))
        start = perf_counter()
        index = api.index(source, dest/"index.json", graph_output_path=dest/"graph.json",
                          chunk_output_path=dest/"chunks.json", binding=SnapshotBinding(**meta["binding"]))
        elapsed = perf_counter() - start
        peak = peak_rss()
    check(len(index.files) == meta["parsed"], "parsed count")
    sizes = {p.name: p.stat().st_size for p in dest.glob("*.json")}
    hashes = {name: sha((dest/name).read_bytes()) for name in sizes}
    check(set(sizes) == set(meta["artifacts"]), "missing artifact")
    write_json(dest/"sample.json", dict(seconds=elapsed, stages=stages, peak_rss_bytes=peak,
               parsed=len(index.files), artifact_bytes=sizes, hashes=hashes))


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--run", required=True)
    args.add_argument("--b01", default="20261223-offline-05")
    args.add_argument("--worker", nargs=2, metavar=("REPO", "ITERATION"), help=argparse.SUPPRESS)
    opts = args.parse_args()
    check(all(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,60}", s) for s in (opts.run, opts.b01)), "run ID")
    build = BASE/opts.b01/"build"
    out = ROOT/"tests/benchmarks/B02"/opts.run
    public = json.loads((ROOT/"eval/results/B01"/opts.b01/"summary.json").read_bytes())
    repos = {r["name"]: r for r in public["repositories"]}
    if opts.worker:
        name, i = opts.worker
        check(name in repos and i in list("012345"), "worker arguments")
        meta = json.loads((build/f"{name}.json").read_bytes())
        measure(build/"source"/name, out/name/i, meta)
        return
    version = json.loads(PLAN.read_bytes())["pycode_reference"]
    subprocess.run(["git", "diff", "--quiet", version, "--", "pycode", "backend"], cwd=ROOT, check=True)
    check(not subprocess.check_output(["git","ls-files","--others","--exclude-standard","--","pycode","backend"],cwd=ROOT), "untracked production files")
    subprocess.run(["git", "check-ignore", "-q", str(out/"sample.json")], cwd=ROOT, check=True)
    out.mkdir(parents=True)
    write_json(out/"environment.json", dict(reference=version, head=subprocess.check_output(
        ["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(), tool_sha256=sha(Path(__file__).read_bytes()),
        python=platform.python_version(), platform=platform.platform(), logical_cpus=os.cpu_count()))
    for name, expected in repos.items():
        source = build/"source"/name
        meta = json.loads((build/f"{name}.json").read_bytes())
        inventory = json.loads((build/f"{name}-inventory.json").read_bytes())
        check(sha(json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode()) ==
              expected["inventory_sha256"] and meta["binding"]["commit_sha"] == expected["commit"], "source binding")
        verify(source, inventory)
        from pycode.scanner import scan_python_files
        files = scan_python_files(source)
        loc = sum(len(p.read_bytes().splitlines()) for p in files)
        check(len(files) == expected["parsed"], "source count")
        (out/name).mkdir()
        write_json(out/name/"input.json", dict(commit=expected["commit"], files=len(files), physical_lines=loc))
        for i in range(6):
            subprocess.run([sys.executable, "-B", __file__, "--run", opts.run, "--b01", opts.b01,
                            "--worker", name, str(i)], check=True, cwd=ROOT)
            print(name, i, flush=True)
        verify(source, inventory)


if __name__ == "__main__":
    main()
