"""Adapters limited to the B05 Compose project: pinned sources and provider accounting."""
from contextvars import ContextVar
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
from time import perf_counter
from uuid import uuid4

from backend.app.infrastructure.repositories import GitRepositorySource, RepositoryRevision, RepositoryWorkspace


STRATEGY = ContextVar("b05_strategy", default=None)
RUN = ContextVar("b05_run", default=None)


class Sources(GitRepositorySource):
    def __init__(self):
        self.commits = json.loads(Path("/b05/sources.json").read_bytes())

    def name(self, repo_url, branch):
        prefix = "https://github.com/benchmark-b05/"
        name = repo_url.removeprefix(prefix).removesuffix(".git")
        if branch != "fixture" or repo_url != prefix + name + ".git" or name not in self.commits:
            raise ValueError("source outside fixed B05 fixture")
        return name

    def validate(self, repo_url, branch):
        self.name(repo_url, branch)

    def clone(self, repo_url, branch, destination, *, project_id=None):
        name = self.name(repo_url, branch)
        folder = "project" if name == "pycode" else "public"
        shutil.copytree(Path("/fixtures") / folder / name, destination, copy_function=shutil.copyfile)
        (destination / ".git").mkdir()
        (destination / ".git/b05-commit").write_text(self.commits[name], encoding="ascii")
        return RepositoryRevision("fixture", self.commits[name])

    def update(self, repo_url, branch, repository, *, project_id=None):
        name = self.name(repo_url, branch)
        return RepositoryRevision("fixture", self.commits[name])

    def resolve_head(self, repository, *, project_id=None):
        return (repository / ".git/b05-commit").read_text(encoding="ascii")

    def checkout_exact(self, repository, commit_sha, *, project_id=None):
        if not self.commit_available(repository, commit_sha, project_id=project_id):
            raise ValueError("unexpected B05 checkout")

    def protect_snapshot(self, repository, snapshot_id, commit_sha, *, project_id=None):
        self.checkout_exact(repository, commit_sha, project_id=project_id)

    def commit_available(self, repository, commit_sha, *, project_id=None):
        return commit_sha in self.commits.values() and self.resolve_head(repository) == commit_sha


def write(path, value):
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False)


def install_audit():
    import openai
    from backend.app.services.agent_runs import AgentRunService
    from pycode.engine import PyCodeEngine

    original_factory = openai.OpenAI
    original_execute = AgentRunService._execute_strategy
    original_agent = PyCodeEngine.run_agent
    profile = os.environ.get("B05_THINKING", "default")
    if profile not in ("default", "no_think"):
        raise ValueError("unsupported B05 reasoning profile")

    def isolated_agent(self, *args, **kwargs):
        return original_agent(self, *args, **dict(kwargs, enable_memory=False, enable_memory_extraction=False))

    def execute(self, run, *args, **kwargs):
        token = RUN.set(str(run.id))
        try:
            return original_execute(self, run, *args, **kwargs)
        finally:
            RUN.reset(token)

    def audit(create):
        def wrapped(**kwargs):
            run_id = RUN.get()
            if run_id is None or kwargs.get("model") != "hy4":
                raise ValueError("B05 model or run identity")
            folder = Path("/b05/provider") / run_id
            folder.mkdir(exist_ok=True)
            key = uuid4().hex
            extra = dict(kwargs.get("extra_body") or {})
            capped = any(name in kwargs or name in extra for name in
                         ("max_tokens", "max_completion_tokens", "max_output_tokens"))
            if capped:
                raise ValueError("unexpected B05 output cap")
            if profile == "no_think":
                if "messages" in kwargs:
                    extra["reasoning_effort"] = "no_think"
                else:
                    kwargs["reasoning"] = {"effort": "none"}
                if extra:
                    kwargs["extra_body"] = extra
            write(folder / f"{key}.request.json", {"model": "hy4", "has_output_cap": capped, "profile": profile})
            row = dict(status=None, error=None, request_id=None, usage=None, model=None, finish_reason=None, profile=profile)
            started = perf_counter()
            try:
                result = create(**kwargs)
                usage = getattr(result, "usage", None)
                choices = getattr(result, "choices", None)
                row.update(status=200, request_id=getattr(result, "_request_id", None) or result.id,
                           model=result.model, usage=usage.model_dump() if usage is not None else None,
                           finish_reason=choices[0].finish_reason if choices else getattr(result, "status", None))
                return result
            except Exception as exc:
                row.update(status=getattr(exc, "status_code", None), error=type(exc).__name__,
                           request_id=getattr(exc, "request_id", None))
                if row["status"] in (401, 402, 403, 429):
                    marker = Path("/b05/state/stop.json")
                    try:
                        write(marker, {"status": row["status"]})
                    except FileExistsError:
                        pass
                raise
            finally:
                row["seconds"] = round(perf_counter() - started, 4)
                write(folder / f"{key}.response.json", row)
        return wrapped

    def factory(**kwargs):
        if Path("/b05/state/stop.json").exists():
            raise RuntimeError("B05 provider paused after account or quota error")
        client = original_factory(**kwargs)
        client.chat.completions.create = audit(client.chat.completions.create)
        client.responses.create = audit(client.responses.create)
        return client

    PyCodeEngine.run_agent = isolated_agent
    AgentRunService._execute_strategy = execute
    openai.OpenAI = factory


def main():
    from argparse import ArgumentParser
    from backend.app import runtime

    ap = ArgumentParser(description=__doc__)
    ap.add_argument("role", choices=("api", "worker", "beat"))
    args = ap.parse_args()
    if os.environ.get("B05_ISOLATED") != "true" or os.environ.get("OPENAI_MODEL") != "hy4":
        raise SystemExit("isolated hy4 service required")
    runtime.repository_workspace_from_environment = lambda: RepositoryWorkspace(
        Path(os.environ["PYCODE_WORKSPACE_ROOT"]), Sources())
    if args.role == "api":
        import uvicorn
        from backend.app.integrations.pycode import PyCodeAdapter
        from backend.app.main import app

        decide = PyCodeAdapter.decide_question

        def strategy(question, target=None):
            decision = decide(question, target)
            if STRATEGY.get() == "always-agent":
                return replace(decision, strategy="agent", evidence_requirement="multi_step")
            return decision

        @app.middleware("http")
        async def force_agent(request, call_next):
            token = STRATEGY.set(request.headers.get("x-b05-strategy"))
            try:
                return await call_next(request)
            finally:
                STRATEGY.reset(token)

        @app.get("/b05/fixture", include_in_schema=False)
        def identity():
            return dict(project=os.environ["B05_PROJECT"], model="hy4")

        PyCodeAdapter.decide_question = staticmethod(strategy)
        uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False)
    elif args.role == "worker":
        provider = json.loads(Path("/b05-provider.json").read_bytes())
        os.environ.update(provider)
        install_audit()
        from backend.app.worker import app
        app.worker_main(["worker", "--loglevel=WARNING", "--pool=prefork", "--concurrency=4", "--hostname=b05@%h"])
    else:
        from backend.app.worker import app
        app.start(["beat", "--loglevel=WARNING", "--schedule=/tmp/b05-beat"])


if __name__ == "__main__":
    main()
