"""Run loopback-only HTTP, Celery, and SSE measurements against the B03 Compose fixture."""
import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from statistics import mean
import subprocess
from time import perf_counter
from uuid import uuid4

import httpx

from b01_index import ROOT, check, write_json
from b03_stack import B03, PORTS, read
from scripts.benchmarks.b14_load import percentile

API = "/api/v1"
FIXTURE = "https://github.com/example/b03-fixture.git"
PASSWORD = "benchmark only B03 fixture account"
READS = ["projects"]*3+["history"]*3+["graph"]*2+["task"]*2
HTTP_EXPECTED = {200,202,429}
QUESTIONS = {
    "fast":dict(question="Explain the implementation in service.py", target="service.py"),
    "agent":dict(question="Investigate step by step how the cross-module call chain reaches serve."),
}


def millis(values):
    return dict(n=len(values),p50_ms=percentile(values,.5),p95_ms=percentile(values,.95))


def stamp(value):
    return datetime.fromisoformat(value.replace("Z","+00:00")).timestamp()


def lengths(rows):
    return dict(Counter(str(r["status"]) for r in rows))


class Runner:
    def __init__(self,out,client):
        self.out,self.client = out,client
        self.actors = []

    async def send(self,method,path,actor=None,**kwargs):
        headers = dict(kwargs.pop("headers",{}))
        if actor:
            headers["Authorization"] = "Bearer "+actor["token"]
        return await self.client.request(method,path,headers=headers,**kwargs)

    async def observe_get(self,path,actor,observation):
        # Recover read-only collection from brief transport errors. POSTs are
        # never replayed, so successful submissions retain their original IDs.
        for attempt in range(3):
            try:
                return await self.send("GET",path,actor)
            except httpx.RequestError as exc:
                observation.setdefault("observer_errors",[]).append(type(exc).__name__)
                if attempt==2:
                    return None
                await asyncio.sleep(.25*(attempt+1))

    async def guard(self):
        check(read(self.out/"manifest.json")["compose_project"].startswith("pycode-b03-"),"test project")
        r = await self.send("GET","/b03/resources")
        check(r.status_code==200 and "checked_out" in r.json(),"missing B03 fixture marker")
        ready = await self.send("GET","/ready")
        check(ready.status_code==200 and all(ready.json()["checks"].values()),"fixture not ready")

    async def login(self, actor):
        response = await self.send("POST",API+"/auth/login",json=dict(account_name=actor["name"],password=PASSWORD))
        check(response.status_code==200,f"login: {response.status_code}")
        actor["token"] = response.json()["access_token"]

    async def prepare(self,n):
        ids = self.out/"actors.json"
        if ids.is_file():
            self.actors = read(ids)
            check(len(self.actors)==n,"prepared actor count")
            for actor in self.actors:
                await self.login(actor)
            return
        for i in range(n):
            label = "b03-"+self.out.name+f"-{i:02}"
            actor = {"name":label}
            registered = await self.send("POST",API+"/auth/register",json=dict(account_name=label,password=PASSWORD))
            check(registered.status_code in {201,409},f"register: {registered.status_code}")
            await self.login(actor)
            created = await self.send("POST",API+"/projects",actor,json=dict(name=label,repo_url=FIXTURE,branch="fixture"))
            check(created.status_code==201,f"project: {created.status_code}")
            actor["project"] = API+"/projects/"+created.json()["id"]
            indexed = await self.send("POST",actor["project"]+"/index",actor)
            check(indexed.status_code==202,f"index: {indexed.status_code}")
            actor["index_task"] = indexed.json()["task_id"]
            self.actors.append(actor)
        for actor in self.actors:
            await self.task(actor,actor["index_task"])
            p = await self.send("GET",actor["project"],actor)
            check(p.is_success and p.json()["status"]=="ready","fixture snapshot")
            actor["snapshot"] = p.json()["current_snapshot_id"]
            row = await self.submit(actor,"fast")
            check(row["status"]==202,"seed history submit")
            view = await self.finished(actor,row)
            check(view["status_final"]=="completed" and view["strategy"]=="fast","seed history run")
            actor["task"] = row["task_id"]
        write_json(ids,[{k:v for k,v in a.items() if k!="token"} for a in self.actors])
        print("Prepared",n,"accounts and fixed ready snapshots.",flush=True)

    async def task(self,actor,task_id,observe=None):
        end = perf_counter()+180
        while perf_counter()<end:
            r = await self.observe_get(API+f"/tasks/{task_id}",actor,observe if observe is not None else {})
            if r is None:
                await asyncio.sleep(.3)
                continue
            check(r.is_success,f"task status: {r.status_code}")
            item = r.json()
            if observe is not None:
                observe["server_state"] = item["status"]
                observe["observed_start"] = item["started_at"]
            if item["status"] in {"completed","failed","cancelled"}:
                return item
            await asyncio.sleep(.3)
        return {"status":"not_terminal","created_at":None,"started_at":None,"finished_at":None,
                "attempt_count":None,"error_code":"drain_timeout"}

    async def submit(self,actor,scenario):
        start = perf_counter()
        row = dict(scenario=scenario,request_time=start)
        try:
            response = await self.send("POST",actor["project"]+"/questions",actor,
                  headers={"Idempotency-Key":uuid4().hex},json=QUESTIONS[scenario])
            row.update(status=response.status_code,submit_ms=(perf_counter()-start)*1000)
            body = response.json()
            if response.status_code==202:
                row.update(run_id=body["run_id"],task_id=body["task_id"],accepted_at=perf_counter(),server_state="queued")
            else:
                error=body.get("detail",body)
                row["error_code"] = error.get("code") if isinstance(error,dict) else "request_validation"
        except httpx.RequestError:
            row.update(status=0,submit_ms=(perf_counter()-start)*1000,error_code="client_transport")
        return row

    async def finished(self,actor,row):
        task = await self.task(actor,row["task_id"],observe=row)
        run = await self.observe_get(API+f"/agent-runs/{row['run_id']}",actor,row)
        if run is not None:
            check(run.is_success,f"run detail: {run.status_code}")
        detail=run.json() if run is not None else {"execution_metadata":None}
        if run is not None and task["status"]=="completed":
            check(detail["status"]=="completed","task/run mismatch")
        times = {}
        for label,later,earlier in (("queue_ms","started_at","created_at"),("execute_ms","finished_at","started_at")):
            if task[later] and task[earlier]:
                times[label]=1000*(stamp(task[later])-stamp(task[earlier]))
        return dict(times, status_final=task["status"],attempts=task["attempt_count"],
                    final_visible=perf_counter(),strategy=(detail["execution_metadata"] or {}).get("strategy"),
                    task_error=task["error_code"],created_at=task["created_at"],
                    worker_started_at=task["started_at"],worker_finished_at=task["finished_at"])

    async def stream(self,actor,run_id,*,after=None,limit=None):
        path = API+f"/agent-runs/{run_id}/events"
        headers = {"Authorization":"Bearer "+actor["token"]}
        if after is not None:
            headers["Last-Event-ID"] = str(after)
        events,first,gaps = [],None,0
        start = perf_counter()
        async with self.client.stream("GET",path,headers=headers) as response:
            check(response.status_code==200,f"SSE HTTP {response.status_code}")
            kind = ""
            async for line in response.aiter_lines():
                if line.startswith("event: "):
                    kind = line[7:]
                if line.startswith("data: ") and kind=="realtime_trace_gap":
                    gaps += 1
                if line.startswith("data: ") and kind=="trace":
                    item = json.loads(line[6:])
                    if first is None:
                        first = perf_counter()
                    events.append(dict(sequence=item["sequence"], kind=item["event_type"], arrival=perf_counter()))
                    if limit is not None and len(events)>=limit:
                        break
        return dict(events=events,first_ms=(first-start)*1000 if first is not None else None,gaps=gaps)

    async def sse_batch(self,n,scenario,mode):
        tasks = []
        submits = 1 if mode in {"same","reconnect"} else n
        deliveries = []
        for i in range(submits):
            actor = self.actors[i%len(self.actors)]
            row = await self.submit(actor,scenario)
            check(row["status"]==202,f"SSE submit: {row['status']}")
            tasks.append((actor,row))
            if mode=="distinct":
                deliveries.append(asyncio.create_task(self.stream(actor,row["run_id"])))

        async def consume(i):
            actor, row = tasks[i%len(tasks)]
            if mode == "reconnect":
                prefix = await self.stream(actor,row["run_id"],limit=1)
                check(len(prefix["events"])==1,"missing prefix")
                start = perf_counter()
                follow = await self.stream(actor,row["run_id"],after=prefix["events"][-1]["sequence"])
                streams = dict(events=prefix["events"]+follow["events"],first_ms=prefix["first_ms"],
                               gaps=prefix["gaps"]+follow["gaps"],reconnect_ms=follow["first_ms"],
                               reconnect_elapsed_ms=(perf_counter()-start)*1000)
            else:
                streams = await self.stream(actor,row["run_id"])
            return row["run_id"],streams

        if mode=="distinct":
            values=await asyncio.gather(*deliveries,return_exceptions=True)
            streams=[v if isinstance(v,BaseException) else (row["run_id"],v)
                     for (_,row),v in zip(tasks,values)]
        else:
            streams = await asyncio.gather(*(consume(i) for i in range(n)),return_exceptions=True)
        reference = {}
        for actor,row in tasks:
            row.update(await self.finished(actor,row))
            trace = await self.send("GET",API+f"/agent-runs/{row['run_id']}/trace",actor)
            check(trace.is_success,f"trace: {trace.status_code}")
            reference[row["run_id"]] = [e["sequence"] for e in trace.json()["events"]]
        results = []
        for value in streams:
            if isinstance(value,BaseException):
                results.append(dict(client_error=type(value).__name__,complete=False))
                continue
            run,delivery = value
            seq = [e["sequence"] for e in delivery["events"]]
            expected = reference[run]
            results.append(dict(delivery,expected=len(expected),
                missing=len(set(expected)-set(seq)),duplicates=len(seq)-len(set(seq)),
                out_of_order=sum(b<a for a,b in zip(seq,seq[1:])), complete=seq==expected))
        return dict(concurrency=n,mode=mode,scenario=scenario,runs=len(reference),rows=results,
                    routes=dict(Counter(row["strategy"] for _,row in tasks)),
                    tools=sum(e["kind"]=="tool_finished" for r in results[:1] for e in r.get("events",[])))

    async def read_phase(self,concurrency,warmup,duration,mode):
        start=perf_counter()
        sample_time=start+warmup
        end=sample_time+duration
        rows,resources=[],[]
        serial=0
        stop=asyncio.Event()

        async def consume():
            nonlocal serial
            while not stop.is_set() and perf_counter()<end:
                i=serial
                serial+=1
                actor=self.actors[(i//10)%len(self.actors)]
                op=READS[i%10] if mode=="read" else "login"
                path = {"projects":API+"/projects?limit=20","history":actor["project"]+"/analysis-history?limit=10",
                        "graph":actor["project"]+f"/snapshots/{actor['snapshot']}/graph?file_path=service.py&limit=20",
                        "task":API+f"/tasks/{actor['task']}","login":API+"/auth/login"}[op]
                t=perf_counter()
                try:
                    auth = {"json":{"account_name":actor["name"],"password":PASSWORD}} if op=="login" else {}
                    r=await self.send("POST" if auth else "GET",path,actor,**auth)
                    status=r.status_code
                except httpx.RequestError:
                    status=0
                elapsed=(perf_counter()-t)*1000
                if t>=sample_time:
                    rows.append(dict(op=op,status=status,ms=elapsed,at=t-sample_time))

        async def monitor():
            while not stop.is_set() and perf_counter()<end:
                await asyncio.sleep(min(5,max(0,end-perf_counter())))
                now=perf_counter()
                try:
                    r=await self.send("GET","/b03/resources")
                    if r.is_success:
                        resources.append(dict(at=now-start,**r.json()))
                except httpx.RequestError:
                    pass
                recent=[r for r in rows if now-sample_time-30<=r["at"]]
                if (self.out/"memory-stop").is_file():
                    stop.set()
                if now>=sample_time+30 and len(recent)>20 and mean(r["status"] not in {200,429} for r in recent)>.05:
                    stop.set()
        await asyncio.gather(monitor(),*(consume() for _ in range(concurrency)))
        groups = {op:dict(millis([r["ms"] for r in rows if r["op"]==op]),
                         statuses=lengths([r for r in rows if r["op"]==op])) for op in sorted({r["op"] for r in rows})}
        elapsed=min(duration,max(0,perf_counter()-sample_time))
        return dict(concurrency=concurrency,mode=mode,warmup_seconds=warmup,
                    measured_seconds=elapsed,stopped=stop.is_set(),rps=len(rows)/elapsed if elapsed else None,
                    groups=groups,statuses=lengths(rows),resources=resources,rows=rows)

    async def arrival_phase(self,scenario,rate,duration):
        rows,submissions,observers=[],[],[]
        start=perf_counter()
        end=start+duration
        next_at=start
        queue_samples=[]

        async def observe(row,actor,sample_trace):
            trace = (asyncio.create_task(self.stream(actor,row["run_id"],limit=1))
                     if sample_trace else None)
            row.update(await self.finished(actor,row))
            if trace is not None:
                try:
                    first=(await trace)["events"]
                    if first:
                        row["request_to_first_trace_ms"]=(first[0]["arrival"]-row["request_time"])*1000
                except (httpx.RequestError,ValueError) as exc:
                    row["trace_error"]=type(exc).__name__

        async def dispatch(actor,route,sample_trace):
            row=await self.submit(actor,route)
            rows.append(row)
            if row["status"]==202:
                observers.append(asyncio.create_task(observe(row,actor,sample_trace)))

        while next_at<end:
            await asyncio.sleep(max(0,next_at-perf_counter()))
            at=perf_counter()
            if at>=end:
                break
            if (self.out/"memory-stop").is_file():
                break
            recent=[r for r in rows if at-r["request_time"]<=30]
            if (at-start>=30 and len(recent)>10 and
                mean(r["status"] not in HTTP_EXPECTED for r in recent)>.05):
                break
            i=len(submissions)
            actor=self.actors[i%len(self.actors)]
            route=scenario if scenario!="mixed" else ("agent" if i%10 in {2,5,8} else "fast")
            submissions.append(asyncio.create_task(dispatch(actor,route,i%10==0)))
            if not queue_samples or at-start-queue_samples[-1]["seconds"]>=4:
                pending=[r for r in rows if r["status"]==202 and r.get("server_state")=="queued"]
                queue_samples.append(dict(seconds=at-start,queued=len(pending)))
                if pending and at-min(r["accepted_at"] for r in pending)>120:
                    break
            next_at+=1/rate
        await asyncio.sleep(max(0,min(end,next_at)-perf_counter()))
        stop=perf_counter()
        await asyncio.gather(*submissions)
        await asyncio.gather(*observers)
        rows.sort(key=lambda row:row["request_time"])
        accepted=[r for r in rows if r["status"]==202]
        check(len({r["task_id"] for r in accepted})==len(accepted) and
              len({r["run_id"] for r in accepted})==len(accepted),"duplicate task or run")
        completed=[r for r in accepted if r["status_final"]=="completed"]
        duration_actual=stop-start
        return dict(scenario=scenario,target_rps=rate,observed_rps=len(rows)/duration_actual,
                    accepted_rps=len(accepted)/duration_actual,successful_per_minute=len(completed)*60/duration_actual,
                    completed_during_sampling=sum(r["final_visible"]<=stop for r in completed),
                    planned_seconds=duration,actual_seconds=duration_actual,
                    submitted=len(rows),accepted=len(accepted),completed=len(completed),
                    statuses=lengths(rows),admission_codes=dict(Counter(r.get("error_code") for r in rows if r["status"]!=202)),
                    terminal=dict(Counter(r["status_final"] for r in accepted)),
                    routes=dict(Counter(r["strategy"] for r in accepted)),
                    submit=millis([r["submit_ms"] for r in rows]),
                    queue=millis([r["queue_ms"] for r in accepted if "queue_ms" in r]),
                    execution=millis([r["execute_ms"] for r in accepted if "execute_ms" in r]),
                    first_trace_sample=millis([r["request_to_first_trace_ms"] for r in accepted if
                                               "request_to_first_trace_ms" in r]),
                    observation_errors=dict(Counter(e for r in accepted for e in r.get("observer_errors",[]))),
                    mean_service_seconds=mean(r["execute_ms"] for r in completed)/1000 if completed else None,
                    max_queue=max((r["queued"] for r in queue_samples),default=0),
                    drain_seconds=max(0,perf_counter()-stop),queue_samples=queue_samples,rows=rows)


async def execute(opts):
    out=B03/opts.run
    check(not (out/"memory-stop").is_file(),"Docker memory stop triggered")
    limits=httpx.Limits(max_connections=200,max_keepalive_connections=80)
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{PORTS['api']}",trust_env=False,
             timeout=httpx.Timeout(180,connect=10),limits=limits) as client:
        runner=Runner(out,client)
        await runner.guard()
        await runner.prepare(opts.accounts)
        if opts.stage=="smoke":
            phases=[await runner.sse_batch(1,scenario,"reconnect") for scenario in ("fast","agent")]
            check(phases[1]["tools"]>0 and all(p["rows"][0]["complete"] for p in phases),"smoke SSE/tools")
            write_json(out/"smoke.json",phases)
            phase=await runner.read_phase(1,0,30,"read")
            write_json(out/"read-smoke.json",phase)
            print("Smoke done.",phase["statuses"],flush=True)
        elif opts.stage=="read-smoke":
            phase=await runner.read_phase(1,0,30,"read")
            write_json(out/"read-smoke-validated.json",phase)
            print("Read smoke.",phase["statuses"],flush=True)
            check(set(phase["statuses"])=={"200"},"read smoke failure")
        elif opts.stage=="single-user":
            actor=runner.actors[0]
            rows=await asyncio.gather(*(runner.submit(actor,"agent") for _ in range(6)))
            accepted=[r for r in rows if r["status"]==202]
            final=await asyncio.gather(*(runner.finished(actor,row) for row in accepted))
            for row,value in zip(accepted,final):
                row.update(value)
            value=dict(statuses=lengths(rows),codes=dict(Counter(r["error_code"] for r in rows if "error_code" in r)),
                       terminal=dict(Counter(r["status_final"] for r in accepted)),rows=rows)
            write_json(out/"single-user.json",value)
            print("Single user",value["statuses"],value["codes"],flush=True)
        elif opts.stage in {"read","login"}:
            dest=out/opts.stage
            dest.mkdir(exist_ok=True)
            for level in opts.levels:
                for repeat in range(1,opts.rounds+1):
                    file=dest/f"{level}-{repeat}.json"
                    if file.exists():
                        continue
                    phase=await runner.read_phase(level,opts.warmup,opts.seconds,opts.stage)
                    write_json(file,phase)
                    print(opts.stage,level,repeat,round(phase["rps"] or 0,2),phase["statuses"],flush=True)
                    if phase["stopped"]:
                        return
        elif opts.stage=="capacity":
            for scenario in opts.scenarios:
                if scenario=="mixed":
                    check(opts.worker_delay==2, "mixed calibration is only defined for 2 second mock")
                    dest=out/f"capacity-c{opts.worker}-mixed"
                else:
                    suffix="" if opts.worker_delay==2 else f"-d{opts.worker_delay}"
                    dest=out/f"capacity-c{opts.worker}{suffix}"
                dest.mkdir(exist_ok=True)
                file=dest/f"{scenario}-base.json"
                if not file.exists():
                    if scenario=="mixed":
                        singles=out/f"capacity-c{opts.worker}"
                        agent_seconds=read(singles/"agent-base.json")["mean_service_seconds"]
                        interval=agent_seconds*1.2
                        value=await runner.arrival_phase(scenario,1/interval,interval*9.5)
                        check(value["routes"]=={"fast":7,"agent":3},"mixed baseline route ratio")
                    else:
                        nominal=opts.worker_delay*(1 if scenario=="fast" else 4)
                        value=await runner.arrival_phase(scenario,1/(nominal*1.7),max(32,opts.seconds//2))
                    write_json(file,value)
                baseline=read(file)
                check(baseline["mean_service_seconds"] and baseline["accepted"]==baseline["completed"],"low load baseline")
                if opts.baseline_only:
                    print("baseline",opts.worker,opts.worker_delay,scenario,baseline["mean_service_seconds"],flush=True)
                    continue
                for factor in opts.factors:
                    for repeat in range(1,opts.rounds+1):
                        file=dest/f"{scenario}-{factor}-{repeat}.json"
                        if file.exists():
                            continue
                        value=await runner.arrival_phase(scenario,factor*opts.worker/baseline["mean_service_seconds"],opts.seconds)
                        write_json(file,value)
                        print("capacity",opts.worker,scenario,factor,repeat,value["statuses"],value["terminal"],flush=True)
                        if value["terminal"].get("not_terminal",0) or value["actual_seconds"]<opts.seconds-1:
                            return
        else:
            dest=out/"sse"
            dest.mkdir(exist_ok=True)
            for mode in ("same","distinct","reconnect"):
                for level in opts.levels:
                    file=dest/f"{mode}-{level}.json"
                    if not file.exists():
                        value=await runner.sse_batch(level,"agent" if mode!="distinct" else "fast",mode)
                        write_json(file,value)
                        print("sse",mode,level,sum(r["complete"] for r in value["rows"]),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",required=True)
    parser.add_argument("stage",choices=("smoke","read-smoke","read","login","capacity","sse","single-user"))
    parser.add_argument("--accounts",type=int,default=24)
    parser.add_argument("--levels",type=int,nargs="+",default=[1,5,10,20,50])
    parser.add_argument("--seconds",type=int,default=120)
    parser.add_argument("--warmup",type=int,default=30)
    parser.add_argument("--rounds",type=int,default=3)
    parser.add_argument("--worker",type=int,choices=(1,2,4,8),default=1)
    parser.add_argument("--worker-delay",type=int,choices=(2,5),default=2)
    parser.add_argument("--baseline-only",action="store_true")
    parser.add_argument("--factors",type=float,choices=(.5,.8,1.,1.2),nargs="+",default=[.5,.8,1.,1.2])
    parser.add_argument("--scenarios",choices=("fast","agent","mixed"),nargs="+",default=["fast","agent","mixed"])
    opts=parser.parse_args()
    check(re.fullmatch("[a-z0-9][a-z0-9_-]{0,45}",opts.run),"run ID")
    check(1<=opts.accounts<=50 and all(1<=n<=50 for n in opts.levels)
          and opts.seconds>0 and opts.warmup>=0 and opts.rounds>0,"load settings")
    path=B03/opts.run
    subprocess.run(["git","check-ignore","-q",str(path/"smoke.json")],cwd=ROOT,check=True)
    asyncio.run(execute(opts))


if __name__=="__main__":
    main()
