"""Create B04 data, isolated broker and control mounts without reading business settings."""
import argparse
import re
import secrets
import subprocess

from b01_index import ROOT, PLAN, check, write_json
from b03_stack import stack, read

B04=ROOT/"tests/benchmarks/B04"
LIMITS=dict(lease_seconds=12,heartbeat_seconds=2,project_lock_seconds=5,
            scanner_interval_seconds=2,redis_visibility_seconds=30,model_fault_timeout_seconds=2,
            model_read_timeout_seconds=15,
            queued_grace_seconds=2,queued_backoff_max_seconds=4,observation_seconds=45)


def prepare(run):
    ref=read(PLAN)["pycode_reference"]
    subprocess.run(["git","diff","--quiet",ref,"--","pycode","backend","alembic.ini"],cwd=ROOT,check=True)
    check(not subprocess.check_output(["git","ls-files","--others","--exclude-standard","--",
          "pycode","backend"],cwd=ROOT),"unexpected production Python files")
    home=B04/run
    subprocess.run(["git","check-ignore","-q",str(home/"compose.json")],cwd=ROOT,check=True)
    control=home/"control"
    control.mkdir(parents=True)
    project="pycode-b04-"+run
    password=secrets.token_hex(18)
    value=stack(project,password,secrets.token_urlsafe(36),4)
    services=value["services"]
    del services["ingress"]
    del value["networks"]["host_access"]
    env={"B04_ISOLATED":"true","PYCODE_TASK_LEASE_TTL_SECONDS":"12","PYCODE_TASK_HEARTBEAT_INTERVAL_SECONDS":"2",
        "PYCODE_STALE_RECONCILE_INTERVAL_SECONDS":"2","PYCODE_QUEUED_RECONCILE_INTERVAL_SECONDS":"2",
        "PYCODE_QUEUED_PUBLISH_GRACE_SECONDS":"2","PYCODE_QUEUED_RECONCILE_MAX_BACKOFF_SECONDS":"4",
        "PYCODE_PROJECT_LOCK_TTL_SECONDS":"5","PYCODE_PROJECT_LOCK_RENEW_SECONDS":"1",
        "PYCODE_CELERY_VISIBILITY_TIMEOUT_SECONDS":"30","PYCODE_LLM_READ_TIMEOUT_SECONDS":"15",
        "PYCODE_RATE_AGENT_REQUESTS":"500"}
    for role in ("backend","worker","mock"):
        service=services[role]
        service["environment"]=service["environment"]|env
        service["volumes"]=[*service["volumes"],dict(type="bind",source=(ROOT/"eval/tools/b04_fixture.py").as_posix(),
                                target="/b03/b04_fixture.py",read_only=True),
                            dict(type="bind",source=control.as_posix(),target="/b04-control")]
        service["command"]=["python","-m","b04_fixture","api" if role=="backend" else role]
    services["beat"]=dict(services["worker"],command=["python","-m","b04_fixture","beat"])
    write_json(home/"compose.json",value)
    (home/"empty.env").touch()
    write_json(home/"admin.json",dict(project=project,db="pycode_test",password=password))
    write_json(home/"manifest.json",dict(run=run,project=project,reference=ref,
               limits=LIMITS,agent_rate=500,active_task_quota=4,worker_concurrency=4,external_model_calls=0))
    print("Prepared",project)


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run",required=True)
    args=ap.parse_args()
    check(re.fullmatch("[a-z0-9][a-z0-9_-]{0,35}",args.run),"B04 run ID")
    prepare(args.run)
