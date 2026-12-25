"""Run the B04 client on the isolated Docker network and control fault actions on the host."""
import argparse
import os
import re
import subprocess
from time import sleep

from b01_index import ROOT, check, write_json
from b04_stack import B04, read


ACTIONS={
    ("stop","worker"): ("stop","worker"),
    ("start","worker"): ("up","-d","--no-deps","worker"),
    ("kill","-s","SIGKILL","worker"): ("kill","-s","SIGKILL","worker"),
    ("up","-d","beat"): ("up","-d","--no-deps","beat"),
}


def run(home,stage):
    subprocess.run(["git","check-ignore","-q",str(home/"results.json")],cwd=ROOT,check=True)
    admin=read(home/"admin.json")
    project="pycode-b04-"+home.name
    check(admin["project"]==project and admin["db"]=="pycode_test",
          "isolated admin receipt")
    compose=["docker","compose","--env-file",str(home/"empty.env"),"-f",str(home/"compose.json")]
    network=project+"_default"
    check(subprocess.check_output(["docker","network","inspect",network,"--format","{{.Internal}}"],
          cwd=ROOT,text=True).strip()=="true","test internal network")
    bridge=home/"host-actions"
    bridge.mkdir(exist_ok=True)
    target=f"/bench/tests/benchmarks/B04/{home.name}"
    command=["docker","run","--rm","--pull","never","--init","--network",network,
             "--name",f"{project}-runner","--label",f"pycode.benchmark={project}",
             "--env","B04_DOCKER_CLIENT=true","--env","PYTHONPATH=/bench",
             "--mount",f"type=bind,source={ROOT/'eval/tools'},target=/bench/eval/tools,readonly",
             "--mount",f"type=bind,source={ROOT/'scripts'},target=/bench/scripts,readonly",
             "--mount",f"type=bind,source={home},target={target}","--entrypoint","python",
             "pycode-backend:local","-B","-u","/bench/eval/tools/b04_run.py","--run",home.name,stage]
    with subprocess.Popen(command,cwd=ROOT) as client:
        while client.poll() is None:
            for path in bridge.glob("*.request.json"):
                token=path.name.removesuffix(".request.json")
                check(re.fullmatch("[a-f0-9]{32}",token),"fixture action filename")
                action=ACTIONS.get(tuple(read(path)))
                check(action is not None,"unsupported fixture action")
                result=subprocess.run([*compose,*action],cwd=ROOT,timeout=60)
                temp=bridge/f"{token}.tmp"
                write_json(temp,dict(returncode=result.returncode))
                os.replace(temp,bridge/f"{token}.response.json")
                path.unlink()
            sleep(.12)
        return client.returncode


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",required=True)
    parser.add_argument("stage",choices=("smoke","formal","faults","audit"))
    args=parser.parse_args()
    check(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,35}",args.run),"run ID")
    raise SystemExit(run(B04/args.run,args.stage))
