"""Opt-in B04 faults and fixed Git revisions for the isolated Docker test project."""
import argparse
from dataclasses import replace
import hashlib
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
from time import monotonic, sleep

from b03_fixture import FILES, FixedSource, MockHandler, RepositoryRevision, RepositoryWorkspace

CONTROL=Path("/b04-control")
VERSIONS=[FILES, FILES | {"service.py":"def serve():\n    return 43\n"}]
REVISIONS=[hashlib.sha1(json.dumps(s,sort_keys=True).encode()).hexdigest() for s in VERSIONS]


def enabled(name):
    return (CONTROL/name).is_file()


def marker(name,**fields):
    path=CONTROL/f"{name}.seen"
    try:
        with path.open("x",encoding="utf-8") as stream:
            json.dump(fields,stream)
    except FileExistsError:
        pass


def gate(name,**scope):
    if enabled(name):
        marker(name,**scope)
        deadline=monotonic()+60
        while enabled(name) and monotonic()<deadline:
            sleep(.05)
        if enabled(name):
            raise RuntimeError("B04 gate exceeded its safety window")


class VersionedSource(FixedSource):
    def update(self,repo_url,branch,repository,*,project_id=None):
        self.validate(repo_url,branch)
        return RepositoryRevision("fixture",REVISIONS[int(enabled("version-two"))])

    def clone(self,repo_url,branch,destination,*,project_id=None):
        revision=self.update(repo_url,branch,destination,project_id=project_id)
        destination.mkdir()
        (destination/".git").mkdir()
        self.checkout_exact(destination,revision.commit_sha,project_id=project_id)
        return revision

    def checkout_exact(self,repository,commit_sha,*,project_id=None):
        for name,body in VERSIONS[REVISIONS.index(commit_sha)].items():
            (repository/name).write_text(body,encoding="utf-8")

    def resolve_head(self,repository,*,project_id=None):
        data={k:(repository/k).read_text(encoding="utf-8") for k in FILES}
        return REVISIONS[VERSIONS.index(data)]

    def protect_snapshot(self,repository,snapshot_id,commit_sha,*,project_id=None):
        if commit_sha not in REVISIONS or not (repository/".git").is_dir():
            raise ValueError("B04 snapshot references an unknown fixture revision")

    def commit_available(self,repository,commit_sha,*,project_id=None):
        return commit_sha in REVISIONS


class FaultModel(MockHandler):
    def do_POST(self):
        if self.path!="/normal/v1/chat/completions":
            self.response(404,{"error":"B04 fixture endpoint"})
            return
        data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt=data["messages"][0]["content"]
        gate("during-model")
        if enabled("model-timeout"):
            marker("model-timeout")
            sleep(4)
        if enabled("model-invalid"):
            marker("model-invalid")
            self.response(200,dict(id="b04-fixture",object="chat.completion",created=0,choices=[]))
            return
        value=43 if "return 43" in prompt else 42
        print(json.dumps({"local_answer":value}),flush=True)
        try:
            self.response(200,dict(id="b04-fixture",object="chat.completion",created=0,model="b04-fixture",
                choices=[dict(index=0,finish_reason="stop",message=dict(role="assistant",
                    content=f"Fixture service returns {value}. Evidence: service.py."))]))
        except (BrokenPipeError,ConnectionResetError):
            pass


def install_api_faults():
    from kombu.exceptions import OperationalError
    from redis.asyncio import Redis
    from backend.app.infrastructure.celery import CeleryTaskDispatcher
    enqueue=CeleryTaskDispatcher.enqueue_agent_run
    xread=Redis.xread

    def fail_publish(self,task_id):
        if enabled("publish-down"):
            marker("publish-down",task_id=str(task_id))
            raise OperationalError("B04 isolated publication connection unavailable")
        return enqueue(self,task_id)

    async def fail_xread(self,*args,**kwargs):
        if enabled("stream-down"):
            marker("stream-down")
            raise ConnectionError("B04 isolated stream read unavailable")
        return await xread(self,*args,**kwargs)

    CeleryTaskDispatcher.enqueue_agent_run=fail_publish
    Redis.xread=fail_xread


def install_worker_faults():
    from backend.app.integrations.llm import BackendOpenAIClient
    from backend.app.services.agent_runs import AgentRunService
    from backend.app.repositories.sqlalchemy import SqlAlchemyAgentRunRepository
    original_run=AgentRunService._run_agent
    original_complete=SqlAlchemyAgentRunRepository.complete
    original_generate=BackendOpenAIClient.generate_bounded

    def pause_claim(self,*args,**kwargs):
        gate("after-claim",task_id=str(kwargs["task_id"]),run_id=str(kwargs["run_id"]))
        return original_run(self,*args,**kwargs)

    def pause_write(self,run_id,*args,**kwargs):
        gate("before-write",run_id=str(run_id))
        return original_complete(self,run_id,*args,**kwargs)

    def limit_timeout(self,prompt,*,timeout_seconds):
        if enabled("model-timeout"):
            self=replace(self,transport=replace(self.transport,read_timeout_seconds=2))
        return original_generate(self,prompt,timeout_seconds=timeout_seconds)

    AgentRunService._run_agent=pause_claim
    SqlAlchemyAgentRunRepository.complete=pause_write
    BackendOpenAIClient.generate_bounded=limit_timeout


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role",choices=("api","worker","mock","beat"))
    args=parser.parse_args()
    if os.environ.get("B04_ISOLATED")!="true":
        raise SystemExit("isolated B04 service marker required")
    if args.role=="mock":
        ThreadingHTTPServer(("0.0.0.0",8100),FaultModel).serve_forever()
        return
    if (os.environ.get("OPENAI_BASE_URL")!="http://mock:8100/normal/v1" or
        os.environ.get("PYCODE_EMBEDDING_ENABLED")!="false"):
        raise SystemExit("isolated model config required")

    from backend.app import runtime
    runtime.repository_workspace_from_environment=lambda:RepositoryWorkspace(
        Path(os.environ["PYCODE_WORKSPACE_ROOT"]),VersionedSource())
    if args.role=="api":
        install_api_faults()
        import uvicorn
        from backend.app.main import app

        @app.get("/b04/fixture",include_in_schema=False)
        def fixture_identity():
            return dict(mode="isolated",revisions=REVISIONS)

        uvicorn.run(app,host="0.0.0.0",port=8000,access_log=False)
    elif args.role=="worker":
        install_worker_faults()
        from backend.app.worker import app
        app.worker_main(["worker","--loglevel=WARNING","--pool=prefork",
                         "--concurrency=4","--hostname=b04@%h"])
    else:
        from backend.app.worker import app
        app.start(["beat","--loglevel=WARNING","--schedule=/tmp/b04-beat"])


if __name__=="__main__":
    main()
