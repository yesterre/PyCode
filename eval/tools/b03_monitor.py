"""Sample isolated Docker cgroups and set a memory stop marker for the load client."""
import argparse
import json
import re
import subprocess
from time import perf_counter,sleep,time

from b01_index import check
from b03_stack import B03, read


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",required=True)
    args = parser.parse_args()
    check(re.fullmatch("[a-z0-9][a-z0-9_-]{0,45}",args.run),"run ID")
    out=B03/args.run
    project=read(out/"manifest.json")["compose_project"]
    check(project=="pycode-b03-"+args.run,"isolated project")
    above={}
    with (out/"container-stats.jsonl").open("a",encoding="utf-8") as log:
        while not (out/"monitor-stop").exists():
            ids=subprocess.check_output(["docker","ps","-q","--filter",f"label=com.docker.compose.project={project}"],
                                        text=True,timeout=10).split()
            if not ids:
                break
            result=subprocess.run(["docker","stats","--no-stream","--format","{{json .}}",*ids],
                                  text=True,capture_output=True,timeout=20)
            now=perf_counter()
            for line in result.stdout.splitlines():
                row=json.loads(line)
                name=row["Name"]
                check(name.startswith(project+"-"),"unexpected monitored service")
                log.write(json.dumps(dict(at_epoch=time(),data=row))+"\n")
                if float(row["MemPerc"].rstrip("%"))>=90:
                    if now-above.setdefault(name,now)>=30:
                        (out/"memory-stop").touch()
                else:
                    above.pop(name,None)
            log.flush()
            sleep(8)


if __name__=="__main__":
    main()
