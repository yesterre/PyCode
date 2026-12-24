"""Generate an isolated B03 Compose project without loading the application's .env."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import socket
import subprocess

from b01_index import ROOT, PLAN, check, write_json


B03 = ROOT/"tests/benchmarks/B03"
PORTS = {"api":28031, "postgres":25432, "redis":26379}


def read(path):
    return json.loads(path.read_bytes())


def reserve_ports():
    for port in PORTS.values():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",port))


def stack(project, password, secret, concurrency):
    def mount(source, target):
        return dict(type="bind",source=source.as_posix(),target=target,read_only=True)

    common = dict(image="pycode-backend:local",pull_policy="never", working_dir="/app",
        init=True, environment={
            "B03_ISOLATED":"true","PYTHONPATH":"/app:/b03","PYTHON_DOTENV_DISABLED":"1",
            "PYTHONDONTWRITEBYTECODE":"1", "PYTHONUNBUFFERED":"1",
            "DATABASE_URL":f"postgresql+psycopg://b03:{password}@postgres:5432/pycode_test",
            "REDIS_URL":"redis://redis:6379/0","PYCODE_WORKSPACE_ROOT":"/var/lib/pycode/workspaces",
            "PYCODE_JWT_SECRET":secret,"PYCODE_ACCESS_TOKEN_TTL_SECONDS":"3600",
            "PYCODE_EMBEDDING_ENABLED":"false","PYCODE_RETRIEVAL_MODE":"keyword",
            "OPENAI_API_KEY":"b03-local-fixture","OPENAI_BASE_URL":"http://mock:8100/normal/v1",
            "OPENAI_API_TYPE":"chat","OPENAI_MODEL":"b03-fixture","PYCODE_LLM_MAX_RETRIES":"0"},
        volumes=[mount(ROOT/"pycode","/app/pycode"),mount(ROOT/"backend","/app/backend"),
                 mount(ROOT/"alembic.ini","/app/alembic.ini"),
                 mount(ROOT/"eval/tools/b03_fixture.py","/b03/b03_fixture.py"),
                 "workspaces:/var/lib/pycode/workspaces"])
    logging = {"driver":"json-file","options":{"max-size":"10m","max-file":"2"}}
    for_host = lambda source, container: f"127.0.0.1:{PORTS[source]}:{container}"
    healthy = lambda command: dict(test=command, interval="3s", timeout="3s", retries=15, start_period="5s")
    deps = {"migrate":{"condition":"service_completed_successfully"},
            "redis":{"condition":"service_healthy"},"mock":{"condition":"service_healthy"}}
    services = {
        "postgres": dict(image="postgres:16-alpine",pull_policy="never",mem_limit="768m",
            environment=dict(POSTGRES_USER="b03",POSTGRES_PASSWORD=password,POSTGRES_DB="pycode_test"),
            volumes=["postgres:/var/lib/postgresql/data"],
            healthcheck=healthy(["CMD","pg_isready","-U","b03","-d","pycode_test"])),
        "redis": dict(image="redis:7-alpine",pull_policy="never",mem_limit="256m",
            volumes=["broker:/data"],
            healthcheck=healthy(["CMD","redis-cli","ping"])),
        "migrate":dict(common, command=["python","-m","alembic","upgrade","head"],
                       depends_on={"postgres":{"condition":"service_healthy"}}),
        "mock":dict(common,entrypoint=[],command=["python","-m","b03_fixture","mock"],mem_limit="128m",
                    healthcheck=healthy(["CMD","python","-c",
                                         "from urllib.request import urlopen;urlopen('http://127.0.0.1:8100/ready',timeout=2)"])),
        "backend":dict(common,entrypoint=[],command=["python","-m","b03_fixture","api"],depends_on=deps,
                      mem_limit="768m",
                      healthcheck=healthy(["CMD","python","-c",
                                           "from urllib.request import urlopen;urlopen('http://127.0.0.1:8000/ready',timeout=2)"])),
        "worker":dict(common,entrypoint=[],command=["python","-m","b03_fixture","worker","--concurrency",str(concurrency)],
                      depends_on=deps,mem_limit="1536m"),
        "ingress": dict(image="pycode-backend:local",pull_policy="never", entrypoint=[],init=True,
            environment={"B03_ISOLATED":"true","PYTHONPATH":"/app:/b03","PYTHONDONTWRITEBYTECODE":"1"},
            command=["python","-m","b03_fixture","ingress"],mem_limit="256m",
            volumes=[mount(ROOT/"eval/tools/b03_fixture.py","/b03/b03_fixture.py")],
            ports=[for_host("api",8000),for_host("postgres",5432),for_host("redis",6379)],
            networks=["default","host_access"]),
    }
    for service in services.values():
        service["logging"] = logging
    return dict(name=project,services=services,networks={"default":{"internal":True},"host_access":{}},
                volumes={"postgres":{},"broker":{},"workspaces":{}})


def prepare(run, concurrency):
    reference = read(PLAN)["pycode_reference"]
    subprocess.run(["git","diff","--quiet",reference,"--","pycode","backend","alembic.ini"],cwd=ROOT,check=True)
    check(not subprocess.check_output(["git","ls-files","--others","--exclude-standard","--","pycode","backend"],cwd=ROOT),
          "unexpected production Python files")
    directory = B03/run
    subprocess.run(["git","check-ignore","-q",str(directory/"compose.json")],cwd=ROOT,check=True)
    reserve_ports()
    directory.mkdir(parents=True)
    project = "pycode-b03-"+run
    password = secrets.token_hex(18)
    value = stack(project,password,secrets.token_urlsafe(36),concurrency)
    write_json(directory/"compose.json",value)
    (directory/"empty.env").touch(exist_ok=False)
    write_json(directory/"local-admin.json",dict(postgres_password=password,
               database="pycode_test", ports=PORTS, project=project))
    write_json(directory/"manifest.json",dict(run=run,reference=reference,compose_project=project,
               source_sha256=sha256((ROOT/"eval/tools/b03_fixture.py").read_bytes()).hexdigest(),
               worker_pool="prefork", concurrency=concurrency,external_model_requests=0,
               ports=PORTS,internal_network=True))
    print(f"Generated isolated config for {project}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",required=True)
    parser.add_argument("--concurrency",type=int,choices=(1,2,4,8),default=1)
    parser.add_argument("--worker-delay",type=int,choices=(2,5),default=2)
    parser.add_argument("--worker-override",action="store_true")
    opts = parser.parse_args()
    check(re.fullmatch("[a-z0-9][a-z0-9_-]{0,45}",opts.run),"run ID")
    if opts.worker_override:
        directory=B03/opts.run
        check(read(directory/"manifest.json")["compose_project"]=="pycode-b03-"+opts.run,"isolation marker")
        name=f"worker-c{opts.concurrency}-d{opts.worker_delay}.json"
        path=directory/name
        worker=dict(command=["python","-m","b03_fixture","worker","--concurrency",str(opts.concurrency)],
                    environment={"OPENAI_BASE_URL":f"http://mock:8100/{'slow' if opts.worker_delay==5 else 'normal'}/v1"})
        if not path.is_file():
            write_json(path,dict(services={"worker":worker}))
    else:
        prepare(opts.run,opts.concurrency)


if __name__ == "__main__":
    main()
