"""Measure B04 races and targeted recovery in the dedicated local Compose stack."""
import argparse
import asyncio
from collections import Counter
from contextlib import contextmanager
import json
import os
import re
from time import perf_counter
from uuid import UUID, uuid4

import httpx
import psycopg
from psycopg.rows import dict_row

from b01_index import check,write_json
from b03_load import API, FIXTURE, PASSWORD
from b04_stack import B04, LIMITS, read

RACE_SIZES={"smoke":3,"formal":100}
WORKER_FAULTS=("after-claim","during-model","before-write")
DEPENDENCY_FAULTS=("publish-down","stream-down","model-timeout","model-invalid")
TERMINAL={"completed","failed","cancelled"}


class Lab:
    def __init__(self,home,client,db):
        self.home,self.client,self.db=home,client,db
        self.control=home/"control"

    def sql(self,statement,args=()):
        return self.db.execute(statement,args).fetchall()

    async def compose(self,*args):
        bridge=self.home/"host-actions"
        tag=uuid4().hex
        temp=bridge/f"{tag}.tmp"
        write_json(temp,args)
        temp.replace(bridge/f"{tag}.request.json")
        response=await self.until_file(bridge/f"{tag}.response.json",timeout=65)
        check(response["returncode"]==0,f"fixture service action {args}")

    @contextmanager
    def flag(self,name):
        path=self.control/name
        receipt=self.control/(name+".seen")
        receipt.unlink(missing_ok=True)
        with path.open("x"):
            pass
        try:
            yield receipt
        finally:
            path.unlink()

    async def send(self,method,path,actor=None,**kwargs):
        headers=dict(kwargs.pop("headers",{}))
        if actor:
            headers["Authorization"]="Bearer "+actor["token"]
        return await self.client.request(method,path,headers=headers,**kwargs)

    async def get(self,path,actor=None):
        response=await self.send("GET",path,actor)
        check(response.status_code==200,f"GET status {response.status_code}")
        return response.json()

    async def actor(self,name):
        cred=dict(account_name=name,password=PASSWORD)
        created=await self.send("POST",API+"/auth/register",json=cred)
        check(created.status_code in (201,409),f"register {created.status_code}")
        logged=await self.send("POST",API+"/auth/login",json=cred)
        check(logged.status_code==200,f"login {logged.status_code}")
        value=dict(name=name,token=logged.json()["access_token"])
        listing=await self.get(API+"/projects",value)
        # The fixture uses exactly one project per benchmark account.
        found=[x for x in listing["projects"] if x["name"]==name]
        if not found:
            response=await self.send("POST",API+"/projects",value,
                                     json=dict(name=name,repo_url=FIXTURE,branch="fixture"))
            check(response.status_code==201,f"fixture create {response.status_code}")
            found=[response.json()]
        value["project"]=found[0]["id"]
        value["url"]=API+"/projects/"+value["project"]
        meta=await self.get(value["url"],value)
        if not meta["current_snapshot_id"]:
            pending=await self.submit_index(value,name+"-seed")
            await self.wait_tasks([pending["task_id"]],timeout=120)
            meta=await self.get(value["url"],value)
        check(meta["current_snapshot_id"] is not None,"ready snapshot required")
        value["snapshot"]=meta["current_snapshot_id"]
        return value

    async def submit_index(self,actor,key):
        result=await self.send("POST",actor["url"]+"/index",actor,headers={"Idempotency-Key":key})
        check(result.status_code==202,f"fixture index {result.status_code}")
        return result.json()

    async def submit(self,actor,key,suffix=""):
        try:
            response=await self.send("POST",actor["url"]+"/questions",actor,
                 headers={"Idempotency-Key":key},json=dict(question=f"Explain service.py. {suffix}",target="service.py"))
        except httpx.RequestError as exc:
            return dict(status=0,code=type(exc).__name__)
        if response.status_code==202:
            body=response.json()
            return dict(status=202,**{k:body[k] for k in ("run_id","task_id")})
        try:
            body=response.json()
        except ValueError:
            return dict(status=response.status_code,code="non_json_error")
        detail=body.get("detail",{})
        return dict(status=response.status_code,code=detail.get("code") if isinstance(detail,dict) else None)

    def lookup(self,ids):
        return self.sql("""
            SELECT id::text, status, attempt_count, error_code, enqueue_attempt_count,
                   agent_run_id::text, snapshot_id::text, enqueue_confirmed_at IS NOT NULL AS enqueued,
                   started_at::text, finished_at::text, lease_expires_at::text, last_heartbeat_at::text
            FROM background_tasks WHERE id=ANY(%s)
        """,([UUID(i) for i in ids],))

    async def wait_tasks(self,ids,timeout=LIMITS["observation_seconds"]):
        if not ids:
            return []
        stop=perf_counter()+timeout
        while perf_counter()<stop:
            tasks=self.lookup(ids)
            if len(tasks)==len(ids) and all(r["status"] in TERMINAL for r in tasks):
                return tasks
            await asyncio.sleep(.25)
        return self.lookup(ids)

    def active(self):
        return self.sql("SELECT count(*) AS n FROM background_tasks WHERE status IN ('queued','running')")[0]["n"]

    async def ready(self):
        check(read(self.home/"manifest.json")["project"]=="pycode-b04-"+self.home.name,"compose identity")
        fixture=await self.get("/b04/fixture")
        check(fixture["mode"]=="isolated","isolated HTTP endpoint")
        self.revisions=fixture["revisions"]
        check(len(set(self.revisions))==2 and self.revisions[0]!=self.revisions[1],"fixture revision pair")
        check(all((await self.get("/ready"))["checks"].values()),"test dependencies")
        check(self.sql("SELECT current_database() AS db")[0]["db"]=="pycode_test","test database")
        self.db.execute("CREATE SCHEMA IF NOT EXISTS b04_audit")
        self.db.execute("""
          CREATE TABLE IF NOT EXISTS b04_audit.active (
            ordinal bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            project_id uuid, task_id uuid, state text, owner_active int)
        """)
        self.db.execute("""
          CREATE OR REPLACE FUNCTION b04_audit.capture() RETURNS trigger LANGUAGE plpgsql AS $$
          BEGIN
            IF (TG_OP = 'INSERT' OR OLD.status IS DISTINCT FROM NEW.status)
                AND NEW.project_id IS NOT NULL THEN
              INSERT INTO b04_audit.active(project_id,task_id,state,owner_active)
              SELECT NEW.project_id,NEW.id,NEW.status,count(*)
              FROM background_tasks t JOIN projects p ON t.project_id=p.id
              WHERE p.owner_id=(SELECT owner_id FROM projects WHERE id=NEW.project_id)
                AND t.status IN ('queued','running');
            END IF;
            RETURN NEW;
          END;
          $$
        """)
        exists=self.sql("SELECT 1 FROM pg_trigger WHERE tgname='b04_quota_audit'")
        if not exists:
            self.db.execute("""
              CREATE CONSTRAINT TRIGGER b04_quota_audit AFTER INSERT OR UPDATE ON background_tasks
              DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION b04_audit.capture()
            """)

    async def sse(self,actor,run_id):
        async with self.client.stream("GET",API+f"/agent-runs/{run_id}/events",
                headers={"Authorization":"Bearer "+actor["token"]}) as response:
            if response.status_code!=200:
                return dict(status=response.status_code,sequences=[],gaps=0)
            seq=[]
            gaps=0
            async for line in response.aiter_lines():
                if line.startswith("id: "):
                    seq.append(int(line[4:]))
                elif line=="event: realtime_trace_gap":
                    gaps+=1
            return dict(status=200,sequences=seq,gaps=gaps)

    def run_state(self,result):
        return self.sql("""
          SELECT r.status, r.core_started_at IS NOT NULL AS core_started,
                 r.result IS NOT NULL AS has_result, r.snapshot_id::text, s.commit_sha,
                 count(t.id) AS traces, count(DISTINCT t.sequence) AS distinct_sequences,
                 count(*) FILTER (WHERE t.event_type IN ('run_completed','run_failed')) AS terminal_events
          FROM agent_runs r JOIN project_snapshots s ON s.id=r.snapshot_id
          LEFT JOIN trace_events t ON t.run_id=r.id
          WHERE r.id=%s GROUP BY r.id,s.commit_sha
        """,(UUID(result["run_id"]),))[0]

    async def until_file(self,path,timeout=10):
        deadline=perf_counter()+timeout
        while perf_counter()<deadline:
            if path.is_file():
                try:
                    return read(path)
                except (ValueError,PermissionError):
                    pass
            await asyncio.sleep(.08)
        raise ValueError(f"Fixture marker missing: {path.name}")


def counts(rows):
    return dict(Counter(str(r["status"]) for r in rows))


def final_audit(lab):
    def replace_receipt(path,value):
        temporary=path.with_name(f"{path.name}.{uuid4().hex}.tmp")
        write_json(temporary,value)
        temporary.replace(path)

    stranded=lab.sql("""SELECT id::text, status, error_code FROM background_tasks
                      WHERE status IN ('queued','running') ORDER BY id""")
    report=lab.sql("""
        SELECT (SELECT count(*) FROM agent_runs WHERE status IN ('queued','running')) AS active_runs,
          (SELECT count(*) FROM background_tasks WHERE status IN ('completed','failed')
           AND lease_expires_at IS NOT NULL) AS terminal_task_leases,
          (SELECT count(*) FROM background_tasks t JOIN agent_runs r ON r.id=t.agent_run_id
           WHERE t.status<>r.status OR t.snapshot_id IS DISTINCT FROM r.snapshot_id
           OR t.project_id IS DISTINCT FROM r.project_id) AS run_task_mismatches,
          (SELECT count(*) FROM (SELECT agent_run_id FROM background_tasks WHERE agent_run_id IS NOT NULL
           GROUP BY agent_run_id HAVING count(*)>1) d) AS duplicate_run_tasks,
          (SELECT count(*) FROM (SELECT run_id,sequence FROM trace_events
           GROUP BY run_id,sequence HAVING count(*)>1) d) AS duplicate_trace_sequences,
          (SELECT count(*) FROM (SELECT run_id FROM trace_events WHERE event_type IN ('run_completed','run_failed')
           GROUP BY run_id HAVING count(*)>1) d) AS duplicate_terminal_events,
          (SELECT count(*) FROM (SELECT project_id,commit_sha FROM project_snapshots
           GROUP BY project_id,commit_sha HAVING count(*)>1) d) AS duplicate_project_snapshots
    """)[0]
    report["active_tasks"]=len(stranded)
    report["task_statuses"]=dict((row["status"],row["n"]) for row in lab.sql(
        "SELECT status,count(*) AS n FROM background_tasks GROUP BY status ORDER BY status"))
    replace_receipt(lab.home/"final-state.json",report)
    replace_receipt(lab.home/"stranded-tasks.json",stranded)
    for stage in RACE_SIZES:
        folder=lab.home/stage
        quota_files=list(folder.glob("quota-[0-9]*.json"))
        if quota_files:
            ids=[task["task_id"] for path in quota_files for task in read(path)["tasks"]]
            rows=lab.lookup(ids)
            replace_receipt(folder/"quota-drain.json",dict(submitted=len(ids),terminal=counts(rows),
                active_after=sum(row["status"] not in TERMINAL for row in rows),
                error_codes=dict(Counter(row["error_code"] for row in rows if row["error_code"]))))
    print(json.dumps(report,ensure_ascii=False),flush=True)


def links(rows):
    return [dict(task_id=r["task_id"],run_id=r["run_id"]) for r in rows if r["status"]==202]


async def quota(lab,pairs,folder):
    tasks=[]
    await lab.compose("stop","worker")
    try:
        for i,(actor,_) in enumerate(pairs,1):
            path=folder/f"quota-{i:03}.json"
            if path.is_file():
                tasks.extend(row["task_id"] for row in read(path)["tasks"])
                continue
            before=lab.sql(
                "SELECT count(*) AS n FROM background_tasks WHERE project_id=%s AND status IN ('queued','running')",
                (actor["project"],))[0]["n"]
            tag=f"quota-{i}-{uuid4().hex}"
            guesses=await asyncio.gather(*(lab.submit(actor,f"{tag}-{j}",f"unique request {j}") for j in range(50)))
            picked=links(guesses)
            persisted=lab.sql("""
                SELECT id::text AS task_id,agent_run_id::text AS run_id FROM background_tasks
                WHERE project_id=%s AND idempotency_key LIKE %s
            """,(actor["project"],tag+"-%"))
            ids=[k["task_id"] for k in persisted]
            changes=lab.sql("SELECT owner_active FROM b04_audit.active WHERE task_id=ANY(%s) ORDER BY ordinal",
                            ([UUID(x) for x in ids],))
            tasks.extend(ids)
            checks=dict(initially_empty=before==0, accepted_four=len(picked)==len(persisted)==4,
                 only_quota_rejections=all(r["status"]==202 or (r["status"]==429 and
                                       r["code"]=="task_quota_exceeded") for r in guesses),
                 unique_initial_records=len(set(ids))==len(ids) and {k["task_id"] for k in picked}==set(ids),
                 transaction_counts=[x["owner_active"] for x in changes]==list(range(1,5)))
            write_json(path,dict(round=i,responses=counts(guesses),checks=checks,
                       active_counts=[x["owner_active"] for x in changes],tasks=persisted))
            if i%10==0 or i==len(pairs):
                print("quota",i,counts(guesses),flush=True)
    finally:
        await lab.compose("start","worker")
    states=await lab.wait_tasks(tasks,timeout=300)
    write_json(folder/"quota-drain.json",dict(submitted=len(tasks),terminal=counts(states),active_after=lab.active(),
               error_codes=dict(Counter(s["error_code"] for s in states if s["error_code"]))))
    check(len(states)==len(tasks) and all(s["status"] in TERMINAL for s in states),"quota drain")


async def idempotency(lab,pairs,folder):
    for i,(actor,peer) in enumerate(pairs,1):
        path=folder/f"idempotency-{i:03}.json"
        if path.is_file():
            continue
        tag=f"idem-{i}-{uuid4().hex}"
        results=await asyncio.gather(*(lab.submit(actor,tag) for _ in range(20)))
        changed,foreign=await asyncio.gather(lab.submit(actor,tag,"different payload"),lab.submit(peer,tag))
        primary=links(results)
        unique={(r["task_id"],r["run_id"]) for r in primary}
        found=lab.sql("""
            SELECT id::text,agent_run_id::text,project_id::text,enqueue_attempt_count FROM background_tasks
            WHERE idempotency_key=%s AND project_id=ANY(%s)
        """,(tag,[UUID(actor["project"]),UUID(peer["project"])]))
        result=primary[0] if primary else None
        checks=dict(all_replays_accepted=len(primary)==20, same_identity=len(unique)==1,
                    payload_conflict=changed["status"]==409 and changed["code"]=="idempotency_conflict",
                    isolated_other_account=foreign["status"]==202 and foreign["run_id"] not in {r["run_id"] for r in primary},
                    exact_two_db_records=len(found)==2 and len({x["agent_run_id"] for x in found})==2,
                    publish_once=all(x["enqueue_attempt_count"]==1 for x in found))
        write_json(path,dict(round=i,responses=counts(results),changed=changed,other=foreign,
                   primary=result,db=found,checks=checks))
        if i%10==0 or i==len(pairs):
            print("idempotency",i,counts(results),flush=True)
    rows=[read(p) for p in folder.glob("idempotency-[0-9]*.json")]
    ids=[x["id"] for v in rows for x in v["db"]]
    done=await lab.wait_tasks(ids,timeout=300)
    check(len(done)==len(ids) and all(x["status"] in TERMINAL for x in done),"idempotency drain")


async def versioning(lab,pairs,folder):
    for i,(actor,peer) in enumerate(pairs,1):
        partial=folder/f"version-pre-{i:03}.json"
        if partial.is_file():
            continue
        old=read(folder/f"idempotency-{i:03}.json")["primary"]
        check(old is not None,"old run missing")
        before=lab.run_state(old)
        foreign=await asyncio.gather(*(
            lab.send("GET",path,peer) for path in (
              actor["url"], API+f"/tasks/{old['task_id']}",
              actor["url"]+f"/snapshots/{actor['snapshot']}/graph?file_path=service.py",
              API+f"/agent-runs/{old['run_id']}/events")))
        archive,analysis,reindex=await asyncio.gather(
          lab.send("POST",actor["url"]+"/archive",actor),
          lab.submit(actor,f"archive-{i}"),
          lab.send("POST",actor["url"]+"/index",actor,headers={"Idempotency-Key":f"same-{i}"}))
        concurrent_ids=[]
        if analysis["status"]==202:
            concurrent_ids.append(analysis["task_id"])
        if reindex.status_code==202:
            concurrent_ids.append(reindex.json()["task_id"])
        completed=await lab.wait_tasks(concurrent_ids)
        restore=await lab.send("POST",actor["url"]+"/restore",actor)
        known=lab.sql("SELECT commit_sha FROM project_snapshots WHERE project_id=%s",(actor["project"],))
        check(restore.status_code==200,"fixture restore")
        checks=dict(foreign_hidden=all(x.status_code==404 for x in foreign),archive_success=archive.status_code==200,
                allowed_race_outcomes=analysis["status"] in (202,409) and reindex.status_code in (202,409),
                raced_work_terminal=len(completed)==len(concurrent_ids) and all(x["status"] in TERMINAL for x in completed),
                no_duplicate_snapshot=len(known)==1 and known[0]["commit_sha"]==lab.revisions[0],
                old_evidence_on_v1=before["commit_sha"]==lab.revisions[0] and before["has_result"])
        write_json(partial,dict(round=i,old=old,before=before,checks=checks,
              foreign=[x.status_code for x in foreign],race=[archive.status_code,analysis["status"],reindex.status_code]))
    with lab.flag("version-two"):
        for i,(actor,_) in enumerate(pairs,1):
            path=folder/f"version-{i:03}.json"
            if path.is_file():
                continue
            data=read(folder/f"version-pre-{i:03}.json")
            indexed=await lab.submit_index(actor,f"new-version-{i}")
            terminal=await lab.wait_tasks([indexed["task_id"]])
            project=await lab.get(actor["url"],actor)
            old=await lab.get(API+f"/agent-runs/{data['old']['run_id']}",actor)
            ref=(old["result_metadata"] or {}).get("binding",{})
            versions=lab.sql("SELECT commit_sha FROM project_snapshots WHERE project_id=%s",(actor["project"],))
            data["checks"]|=dict(new_index_completed=bool(terminal and terminal[0]["status"]=="completed"),
                 old_result_unchanged=lab.run_state(data["old"])==data["before"],
                 current_snapshot_changed=project["current_snapshot_id"]!=data["before"]["snapshot_id"],
                 exact_version_pair={r["commit_sha"] for r in versions}==set(lab.revisions) and len(versions)==2,
                 old_evidence_binding=ref.get("commit_sha")==lab.revisions[0] and
                                  old["snapshot_id"]==data["before"]["snapshot_id"])
            write_json(path,data)
            if i%10==0 or i==len(pairs):
                print("version",i,list(data["checks"].values()),flush=True)


async def recover_worker(lab,actor,stage,key):
    started=perf_counter()
    killed=False
    try:
        with lab.flag(stage) as marker:
            result=await lab.submit(actor,key)
            check(result["status"]==202,"worker fault submit")
            seen=await lab.until_file(marker)
            before=lab.run_state(result)
            initial=lab.lookup([result["task_id"]])[0]
            marker_bound=not seen.get("run_id") or seen["run_id"]==result["run_id"]
            await lab.compose("kill","-s","SIGKILL","worker")
            killed=True
    finally:
        if killed:
            await lab.compose("start","worker")
    final=(await lab.wait_tasks([result["task_id"]]))[0]
    after=lab.run_state(result)
    pre=stage=="after-claim"
    return dict(elapsed_seconds=perf_counter()-started,stage=stage,initial=initial,
               before=before,terminal=final,after=after,task=result,
               checks=dict(reached_correct_stage=marker_bound and initial["status"]=="running"
                          and before["core_started"]!=pre,
                 expected_task_outcome=final["status"]==("completed" if pre else "failed"),
                 run_task_agree=after["status"]==final["status"],
                 expected_attempts=final["attempt_count"]==(2 if pre else 1),
                 no_duplicate_final=after["traces"]==after["distinct_sequences"]
                    and after["has_result"]==pre and after["terminal_events"]==1,
                 lease_recovery_within_window=perf_counter()-started<=LIMITS["observation_seconds"]))


async def recover_publication(lab,actor,key):
    started=perf_counter()
    with lab.flag("publish-down") as marker:
        response=await lab.submit(actor,key)
        hit=await lab.until_file(marker)
        task_id=hit["task_id"]
        before=lab.lookup([task_id])[0]
    final=(await lab.wait_tasks([task_id]))[0]
    replay=await lab.submit(actor,key)
    return dict(elapsed_seconds=perf_counter()-started,stage="publish-down",
         received=response,initial=before,terminal=final,replay=replay,
         checks=dict(publish_rejected_after_durable_record=response["status"]==503 and before["status"]=="queued"
                     and not before["enqueued"] and before["agent_run_id"] is not None,
           drained=final["status"]=="completed",one_execution=final["attempt_count"]==1,
           retry_published=final["enqueue_attempt_count"]>=2 and final["enqueued"],
           same_task_on_replay=replay.get("task_id")==task_id and replay.get("run_id")==final["agent_run_id"],
           within_window=perf_counter()-started<=LIMITS["observation_seconds"]))


async def recover_stream(lab,actor,key):
    started=perf_counter()
    with lab.flag("during-model") as block:
        result=await lab.submit(actor,key)
        check(result["status"]==202,"stream fault submit")
        await lab.until_file(block)
        with lab.flag("stream-down") as drop:
            broken=await lab.sse(actor,result["run_id"])
            await lab.until_file(drop)
    task=(await lab.wait_tasks([result["task_id"]]))[0]
    stored=await lab.get(API+f"/agent-runs/{result['run_id']}/trace",actor)
    replay=await lab.sse(actor,result["run_id"])
    expected=[e["sequence"] for e in stored["events"]]
    return dict(elapsed_seconds=perf_counter()-started,stage="stream-down",fault_delivery=broken,
          terminal=task,replay=replay,stored_sequences=expected,
          checks=dict(explicit_live_gap=broken["status"]==200 and broken["gaps"]==1,
            earlier_events_are_prefix=broken["sequences"]==expected[:len(broken["sequences"])],
            completed_despite_stream_loss=task["status"]=="completed" and task["attempt_count"]==1,
            exact_terminal_replay=bool(expected) and replay["status"]==200 and replay["sequences"]==expected
                                 and replay["gaps"]==0,
            within_window=perf_counter()-started<=LIMITS["observation_seconds"]))


async def recover_model(lab,actor,stage,key):
    started=perf_counter()
    with lab.flag(stage) as marker:
        result=await lab.submit(actor,key)
        check(result["status"]==202,"model fault submit")
        await lab.until_file(marker)
        failed=(await lab.wait_tasks([result["task_id"]]))[0]
    failed_run=lab.run_state(result)
    healthy=await lab.submit(actor,key+"-healthy")
    check(healthy["status"]==202,"recovery control submit")
    control=(await lab.wait_tasks([healthy["task_id"]]))[0]
    return dict(elapsed_seconds=perf_counter()-started,stage=stage,failure=failed,
        failed_run=failed_run,healthy_control=control,
        checks=dict(failure_visible=failed["status"]=="failed" and bool(failed["error_code"]),
             failure_not_counted_as_success=failed_run["status"]=="failed" and not failed_run["has_result"],
             no_automatic_execution_retry=failed["attempt_count"]==1,
             next_request_completed=control["status"]=="completed" and control["attempt_count"]==1,
             within_window=perf_counter()-started<=LIMITS["observation_seconds"]))


async def faults(lab,folder,actor):
    await lab.compose("up","-d","beat")
    for stage in WORKER_FAULTS+DEPENDENCY_FAULTS:
        for i in range(1,6):
            path=folder/f"{stage}-{i:02}.json"
            if path.exists():
                continue
            key=f"b04-{stage}-{i}-{uuid4().hex}"
            if stage in WORKER_FAULTS:
                result=await recover_worker(lab,actor,stage,key)
            elif stage=="publish-down":
                result=await recover_publication(lab,actor,key)
            elif stage=="stream-down":
                result=await recover_stream(lab,actor,key)
            else:
                result=await recover_model(lab,actor,stage,key)
            write_json(path,result)
            print(stage,i,round(result["elapsed_seconds"],2),list(result["checks"].values()),flush=True)


async def execute(options,home):
    admin=read(home/"admin.json")
    check(admin["project"]=="pycode-b04-"+home.name and admin["db"]=="pycode_test",
          "isolated admin receipt")
    async with httpx.AsyncClient(base_url="http://backend:8000",trust_env=False,
                      timeout=30,limits=httpx.Limits(max_connections=75,max_keepalive_connections=60,
                                                   keepalive_expiry=2)) as client:
        with psycopg.connect(host="postgres",port=5432,user="b03",
                             password=admin["password"],dbname=admin["db"],autocommit=True,
                             row_factory=dict_row,connect_timeout=5) as db:
            lab=Lab(home,client,db)
            await lab.ready()
            folder=home/options.stage
            folder.mkdir(exist_ok=True)
            if options.stage=="audit":
                final_audit(lab)
                return
            if options.stage=="faults":
                actor=await lab.actor("b04-fault-control")
                await faults(lab,folder,actor)
            else:
                n=RACE_SIZES[options.stage]
                sem=asyncio.Semaphore(4)

                async def pair(i):
                    async with sem:
                        values=[await lab.actor(f"b04-{options.stage}-{i:03}-{side}") for side in ("a","b")]
                        return values

                pairs=await asyncio.gather(*(pair(i) for i in range(1,n+1)))
                print(options.stage,"paired accounts ready",len(pairs),flush=True)
                if not (folder/"quota-drain.json").is_file():
                    await quota(lab,pairs,folder)
                await idempotency(lab,pairs,folder)
                await versioning(lab,pairs,folder)
            check(lab.active()==0,"unexpected active tasks")
            print(options.stage,"active tasks",lab.active(),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",required=True)
    parser.add_argument("stage",choices=("smoke","formal","faults","audit"))
    args=parser.parse_args()
    check(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,35}",args.run),"run ID")
    check(os.environ.get("B04_DOCKER_CLIENT")=="true","isolated Docker client required")
    home=B04/args.run
    asyncio.run(execute(args,home))
