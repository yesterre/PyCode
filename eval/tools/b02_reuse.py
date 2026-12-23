"""Measure same-commit index requests through ProjectService using a local Git source."""
import argparse
import json
import os
import re
import subprocess
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from b01_index import BASE, PLAN, ROOT, check, git, write_json
from backend.app.infrastructure.artifacts import SnapshotArtifactStore
from backend.app.infrastructure.projects import ProjectOperationLocks
from backend.app.infrastructure.repositories import GitRepositorySource, RepositoryRevision, RepositoryWorkspace
from backend.app.integrations.pycode import PyCodeAdapter
from backend.app.repositories.memory import InMemoryPersistence, InMemoryUnitOfWork
from backend.app.services.projects import ProjectService


class PinnedSource(GitRepositorySource):
    """Only clone and remote branch resolution are replaced by the pinned local fixture."""
    def __init__(self, objects, commit):
        super().__init__()
        self.objects = objects
        self.revision = RepositoryRevision("fixture", commit)
        check(git(objects, "rev-parse", "FETCH_HEAD").decode().strip() == commit, "source commit")

    def clone(self, url, branch, destination, *, project_id=None):
        git(self.objects, "init", "-q", str(destination))
        git(destination, "config", "core.autocrlf", "false")
        git(destination, "fetch", "--no-tags", "--update-shallow", str(self.objects), self.revision.commit_sha)
        return self.revision

    def update(self, url, branch, ready, *, project_id=None):
        return self.revision


def file_state(directory):
    return {p.relative_to(directory).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in directory.rglob("*") if p.is_file()}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", required=True)
    ap.add_argument("--sources", default="20261223-offline-04-sources")
    args = ap.parse_args()
    check(all(re.fullmatch("[a-z0-9][a-z0-9_-]{0,60}", x) for x in vars(args).values()), "run ID")
    env = {"PYTHON_DOTENV_DISABLED": "1", "PYCODE_EMBEDDING_ENABLED": "false"}
    os.environ.update(env)
    plan = json.loads(PLAN.read_bytes())
    subprocess.run(["git","diff","--quiet",plan["pycode_reference"],"--","pycode","backend"],cwd=ROOT,check=True)
    out = ROOT/"tests/benchmarks/B02"/args.run/"reuse"
    subprocess.run(["git","check-ignore","-q",str(out/"sample.json")],cwd=ROOT,check=True)
    out.mkdir(parents=True)
    for repo in plan["repositories"]:
        name = repo["repo"].split("/")[-1]
        directory = out/name
        directory.mkdir()
        uow = InMemoryUnitOfWork(InMemoryPersistence())
        source = PinnedSource(BASE/args.sources/name, repo["source_commit"])
        workspace = RepositoryWorkspace(directory/"workspace", source)
        adapter = PyCodeAdapter()
        service = ProjectService(uow, adapter, workspace=workspace, operations=ProjectOperationLocks(),
                                 artifacts=SnapshotArtifactStore(workspace.root))
        project = service.create(name, "https://github.com/"+repo["repo"])
        ready = service.index(project.id)
        check(ready.index_summary.file_count == repo["python_paths"], "seed snapshot")
        snapshot = ready.current_snapshot_id
        bundle_dir = workspace.root/str(project.id)/"artifacts"
        before = file_state(bundle_dir)
        check(snapshot is not None and len(before) >= 4, "seed files")
        with patch.object(adapter, "index", side_effect=AssertionError("unexpected rebuild")):
            for i in range(1, 6):
                start = perf_counter()
                result = service.index(project.id)
                elapsed = perf_counter() - start
                after = file_state(bundle_dir)
                check(result.current_snapshot_id == snapshot and before == after, "artifact reuse")
                write_json(directory/f"{i}.json", dict(seconds=elapsed, snapshot_id=str(snapshot),
                           commit=repo["source_commit"], new_artifacts=len(after.keys()-before.keys())))
                print(name, i, flush=True)


if __name__ == "__main__":
    main()
