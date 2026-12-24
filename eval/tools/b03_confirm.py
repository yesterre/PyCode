"""Confirm the highest qualifying exploratory factor for each B03 Worker/route."""
import argparse
import re
import subprocess
import sys
from time import sleep

from b01_index import ROOT, check, write_json
from b03_stack import B03, read
from b03_summary import capacity_suite


def run_command(*args):
    subprocess.run(args,cwd=ROOT,check=True)


def confirm(run):
    out=B03/run
    project="pycode-b03-"+run
    check(read(out/"manifest.json")["compose_project"]==project,"isolated project")
    network=subprocess.check_output(["docker","network","inspect",project+"_default",
        "--format","{{.Internal}}"],cwd=ROOT,text=True).strip()
    check(network=="true","B03 must use an internal network")
    findings=[]
    tool=ROOT/"eval/tools"
    for worker in (1,2,4):
        run_command(sys.executable,"-B",str(tool/"b03_stack.py"),"--run",run,
                    "--worker-override","--concurrency",str(worker))
        run_command("docker","compose","--env-file",str(out/"empty.env"),"-f",str(out/"compose.json"),
                    "-f",str(out/f"worker-c{worker}-d2.json"),"up","-d","--no-deps","worker")
        sleep(8)
        for scenario in ("fast","agent","mixed"):
            folder=out/(f"capacity-c{worker}-mixed" if scenario=="mixed" else f"capacity-c{worker}")
            report=dict(worker=worker,scenario=scenario,confirmed_factor=None,investigated=[])
            for factor in (1.2,1.,.8,.5):
                prefix=f"{scenario}-{factor}-"
                pilot=capacity_suite(folder)[prefix+"1"]
                if not all(pilot["acceptance_checks"].values()):
                    continue
                run_command(sys.executable,"-B",str(tool/"b03_load.py"),"--run",run,
                            "capacity","--worker",str(worker),"--scenarios",scenario,"--factors",str(factor),
                            "--rounds","3","--seconds","40")
                rounds=[row for key,row in capacity_suite(folder).items() if key.startswith(prefix)]
                check(len(rounds)==3,"confirmation stopped before all scheduled rounds")
                passes=sum(all(r["acceptance_checks"].values()) for r in rounds)
                report["investigated"].append(dict(factor=factor,passes=passes))
                if passes==3:
                    report["confirmed_factor"]=factor
                    report["target_rps"]=rounds[0]["target_rps"]
                    break
            findings.append(report)
            print("Confirmed",worker,scenario,report["confirmed_factor"],flush=True)
    write_json(out/"capacity-confirmed.json",findings)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",required=True)
    args=parser.parse_args()
    check(re.fullmatch("[a-z0-9][a-z0-9_-]{0,45}",args.run),"run ID")
    confirm(args.run)
