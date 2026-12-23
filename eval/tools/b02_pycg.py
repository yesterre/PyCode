"""Static PyCG micro-benchmark. Fixed scoring rules are documented in the stage report."""
import argparse
from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile

from b01_index import ROOT, PLAN, check, git, sha, write_json
from pycode.engine import PyCodeEngine
from pycode.graph_builder import build_code_graph

COMMIT = "a159b6d8ee83542bef260c18472f47ff386268e4"
SNIPPETS = "evaluation/micro-benchmark/snippets"


def module_name(path):
    parts = list(Path(path).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def predict(root):
    index = PyCodeEngine().build_index(root, include_graph_metadata=True)
    graph = build_code_graph(index)
    check(graph.schema_version == 4, "expected structured call sites")
    scopes = {s["id"]: s for s in graph.scopes}
    predicted = set()
    omitted = Counter()
    for site in graph.call_sites:
        if site["resolution"] != "static":
            omitted[site["resolution"]] += 1
            continue
        caller = scopes[site["scope_id"]]
        if caller["kind"] == "opaque":
            omitted["opaque_scope"] += 1
            continue
        while caller["kind"] == "class":
            caller = scopes[caller["parent_id"]]
        target = scopes[site["target_id"]]
        if target["kind"] not in {"function", "method"}:
            omitted["non_function_target"] += 1
            continue
        origin = module_name(caller["path"])
        if caller["kind"] != "module":
            origin += "." + caller["name"]
        predicted.add((origin, module_name(target["path"])+"."+target["name"]))
    return predicted, omitted


def classify(edge, modules):
    for node in edge:
        if not any(node == mod or node.startswith(mod+".") for mod in modules):
            return "external"
    if any("<lambda" in node for node in edge):
        return "lambda"
    return "included"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    check(re.fullmatch("[a-z0-9][a-z0-9_-]{0,60}", args.run), "run ID")
    out = ROOT/"tests/benchmarks/B02"/args.run
    repo = out/"pycg.git"
    check(git(repo, "rev-parse", "FETCH_HEAD").decode().strip() == COMMIT, "PyCG SHA")
    subprocess.run(["git","diff","--quiet",json.loads(PLAN.read_bytes())["pycode_reference"],
                    "--","pycode"],cwd=ROOT,check=True)
    subprocess.run(["git","check-ignore","-q",str(out/"pycg/case.json")],cwd=ROOT,check=True)
    dest = out/"pycg"
    dest.mkdir()
    # Only the .py blobs enter each engine root. No test program or upstream verifier is run.
    with ZipFile(BytesIO(git(repo, "archive", "--format=zip", COMMIT+":"+SNIPPETS))) as archive:
        entries = archive.namelist()
        cases = sorted(Path(p).parent for p in entries if p.endswith("/callgraph.json"))
        check(len(cases) == 696 and len({p.parts[0] for p in cases}) == 34, "case inventory")
        rows = []
        for case in cases:
            root = dest/"source"/case
            prefix = case.as_posix()+"/"
            modules = set()
            for path in entries:
                if not path.startswith(prefix) or not path.endswith(".py"):
                    continue
                local = path[len(prefix):]
                target = root/local
                check(target.resolve().is_relative_to(root.resolve()), "source path")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(path))
                modules.add(module_name(local))
            failure = None
            try:
                predicted, omitted = predict(root)
            except (ValueError, SyntaxError, UnicodeError, RecursionError, UnboundLocalError) as exc:
                failure = type(exc).__name__
                predicted, omitted = set(), Counter()
            truth = json.loads(archive.read(prefix+"callgraph.json"))
            edges = {(caller, target) for caller, targets in truth.items() for target in targets}
            included = {edge for edge in edges if classify(edge, modules) == "included"}
            excluded = Counter(classify(edge, modules) for edge in edges-included)
            rows.append(dict(case=case.as_posix(), group=case.parts[0], failure=failure,
                             tp=sorted(included & predicted), fp=sorted(predicted-included),
                             fn=sorted(included-predicted), excluded=dict(excluded),
                             omitted_sites=dict(omitted)))
    write_json(dest/"cases.json", rows)
    print("Scored", len(rows), "cases. Tool SHA-256", sha(Path(__file__).read_bytes()))


if __name__ == "__main__":
    main()
