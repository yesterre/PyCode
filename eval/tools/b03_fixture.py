"""Isolated B03 container entrypoints for a fixed source and local model transport."""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from select import select
import socket
from socketserver import BaseRequestHandler, ThreadingTCPServer
from threading import Thread
from time import sleep

from backend.app.infrastructure.repositories import GitRepositorySource, RepositoryRevision, RepositoryWorkspace

REPO = "https://github.com/example/b03-fixture.git"
FILES = {
    "main.py": "from service import serve\n\ndef main():\n    return serve()\n",
    "service.py": "def serve():\n    return 42\n",
}
FIXTURE_REVISION = hashlib.sha1(json.dumps(FILES, sort_keys=True).encode()).hexdigest()


class FixedSource(GitRepositorySource):
    def validate(self, repo_url, branch):
        if repo_url != REPO or branch not in (None, "fixture"):
            raise ValueError("Only the B03 repository fixture is allowed")

    def clone(self, repo_url, branch, destination, *, project_id=None):
        revision = self.update(repo_url, branch, destination, project_id=project_id)
        destination.mkdir()
        (destination/".git").mkdir()
        for name, body in FILES.items():
            (destination/name).write_text(body, encoding="utf-8")
        return revision

    def update(self, repo_url, branch, repository, *, project_id=None):
        self.validate(repo_url, branch)
        return RepositoryRevision("fixture", FIXTURE_REVISION)

    def checkout_exact(self, repository, commit_sha, *, project_id=None):
        if commit_sha != FIXTURE_REVISION or self.resolve_head(repository) != commit_sha:
            raise ValueError("Wrong fixture binding")

    def resolve_head(self, repository, *, project_id=None):
        if {k:(repository/k).read_text(encoding="utf-8") for k in FILES} != FILES:
            raise ValueError("Fixture bytes changed")
        return FIXTURE_REVISION

    def protect_snapshot(self, repository, snapshot_id, commit_sha, *, project_id=None):
        self.checkout_exact(repository, commit_sha)

    def commit_available(self, repository, commit_sha, *, project_id=None):
        return self.resolve_head(repository) == commit_sha


class MockHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/ready":
            self.response(200, {"fixture":True})
        else:
            self.response(404, {"error":"unknown fixture path"})

    def do_POST(self):
        if not self.path.startswith(("/normal/v1/chat/completions", "/slow/v1/chat/completions")):
            self.response(404, {"error":"unknown fixture path"})
            return
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size < 4_000_000:
            self.response(400, {"error":"invalid fixture request size"})
            return
        data = json.loads(self.rfile.read(size))
        prompt = data["messages"][0]["content"]
        delay = 5 if self.path.startswith("/slow/") else 2
        if prompt.startswith("You are the PyCode LLM Planner."):
            response = json.dumps([dict(tool="retrieve_context", arguments={"question":"serve"},
                                        reason="inspect implementation", required=False)])
            stage = "plan"
        elif prompt.startswith("You are the PyCode LLM Next-Action Planner."):
            turn = json.loads(prompt.split("Next-action input:\n")[-1])["turn"]["turn_index"]
            if turn <= 1:
                response = json.dumps(dict(action_type="tool_call", tool_name="retrieve_context",
                                           arguments={"question":"service.py"}, reason="confirm definition"))
                stage = "tool_choice"
            else:
                response = json.dumps(dict(action_type="final_answer", final_answer="Fixture service returns 42.",
                                           reason="retrieved fixed code"))
                stage = "finish"
        else:
            response = "Fixture service returns 42. Evidence: service.py."
            stage = "direct"
        sleep(delay)
        print(json.dumps(dict(stage=stage, fixture_delay=delay)), flush=True)
        self.response(200, dict(id="b03-fixture", object="chat.completion", created=0, model="b03-fixture",
                      choices=[dict(index=0, finish_reason="stop", message=dict(role="assistant", content=response))]))

    def response(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class Relay(BaseRequestHandler):
    def handle(self):
        try:
            with socket.create_connection(self.server.upstream, timeout=5) as upstream:
                upstream.settimeout(None)
                peers = {self.request:upstream,upstream:self.request}
                while peers:
                    readable, _, _ = select(peers,[],[],180)
                    if not readable:
                        return
                    for origin in readable:
                        data = origin.recv(65536)
                        if data:
                            peers[origin].sendall(data)
                        else:
                            peers.pop(origin).shutdown(socket.SHUT_WR)
        except OSError:
            return


def ingress():
    class Server(ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    for hostname,port in (("postgres",5432),("redis",6379)):
        server = Server(("0.0.0.0",port),Relay)
        server.upstream = (hostname,port)
        Thread(target=server.serve_forever,daemon=True).start()
    with Server(("0.0.0.0",8000),Relay) as http:
        http.upstream = ("backend",8000)
        http.serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=("api","worker","mock","ingress"))
    parser.add_argument("--concurrency", type=int, default=1)
    args = parser.parse_args()
    if os.environ.get("B03_ISOLATED") != "true":
        raise SystemExit("B03 isolation marker required")
    if args.service == "ingress":
        ingress()
        return
    if args.service == "mock":
        ThreadingHTTPServer(("0.0.0.0",8100),MockHandler).serve_forever()
        return

    from backend.app import runtime
    from backend.app.config import validate_deployment_configuration
    if os.environ["OPENAI_BASE_URL"] not in {"http://mock:8100/normal/v1","http://mock:8100/slow/v1"} or os.environ["PYCODE_EMBEDDING_ENABLED"] != "false":
        raise SystemExit("B03 model settings are not isolated")
    runtime.repository_workspace_from_environment = lambda: RepositoryWorkspace(
        Path(os.environ["PYCODE_WORKSPACE_ROOT"]), FixedSource())
    validate_deployment_configuration(args.service)
    if args.service == "worker":
        from backend.app.worker import app
        app.worker_main(["worker","--loglevel=WARNING","--pool=prefork",
                         f"--concurrency={args.concurrency}","--hostname=b03@%h"])
    else:
        import uvicorn
        from backend.app.main import app

        @app.get("/b03/resources",include_in_schema=False)
        def resources():
            from resource import RUSAGE_SELF, getrusage
            pool = app.state.database._engine
            return dict(checked_out=pool.pool.checkedout() if pool else 0,
                        peak_rss_bytes=getrusage(RUSAGE_SELF).ru_maxrss*1024)

        uvicorn.run(app,host="0.0.0.0",port=8000,access_log=False)


if __name__ == "__main__":
    main()
