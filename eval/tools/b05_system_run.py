"""Run B05 through questions API, test PostgreSQL and the hy4 Celery worker."""
import argparse
import asyncio
from collections import Counter
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
from time import perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

from b01_index import BASE, ROOT, PLAN, check, sha, verify, write_json
from b03_stack import read, stack
from b05_cases import SUPPLEMENT

B01 = BASE / "20261223-offline-05"
B05 = ROOT / "tests/benchmarks/B05"


MODEL = "hy4"
TASK_LIMITS = dict(PYCODE_AGENT_MAX_RUNTIME_SECONDS="900", PYCODE_AGENT_MAX_TURNS="10",
                   PYCODE_AGENT_MAX_MODEL_CALLS="24", PYCODE_LLM_READ_TIMEOUT_SECONDS="300")
API = "/api/v1"
TERMINAL = {"completed", "failed"}


def prepare(home, reasoning):
    import secrets
    from dotenv import dotenv_values
    from b05_smoke import select_cases

    settings = dotenv_values(ROOT / ".env", interpolate=False)
    provider = {key: os.environ.get(key, settings.get(key)) for key in
                ("OPENAI_MODEL", "OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_API_TYPE")}
    url = urlsplit(provider["OPENAI_BASE_URL"] or "")
    check(provider["OPENAI_MODEL"] == MODEL and provider["OPENAI_API_KEY"] and
          provider["OPENAI_API_TYPE"] in ("chat", "responses") and url.scheme == "https" and
          url.hostname == "tokenhub.tencentmaas.com" and not (url.username or url.password or url.query or url.fragment),
          "configured TokenHub hy4 required")
    plan = read(PLAN)
    subprocess.run(["git", "diff", "--quiet", plan["pycode_reference"], "--", "backend", "pycode", "alembic.ini"],
                   cwd=ROOT, check=True)
    formal, smoke = select_cases(plan)
    commits = {row["repo"].rsplit("/", 1)[-1]: row["commit"] for row in formal + smoke}
    for name, commit in commits.items():
        base = B01 / ("smoke" if name == "pycode" else "build")
        check(read(base / f"{name}.json")["binding"]["commit_sha"] == commit, "pinned source commit")
        verify(base / "source" / name, read(base / f"{name}-inventory.json"))

    home.mkdir(parents=True)
    (home / "provider").mkdir()
    scoring = home / "scoring"
    scoring.mkdir()
    cases, labels = [], []
    for uid, repo, question, target, expected, path, first, last, facts in SUPPLEMENT:
        base = B01 / ("smoke" if repo == "pycode" else "build")
        file = base / "source" / repo / path
        if first:
            lines = file.read_text(encoding="utf-8-sig").splitlines()
            check(1 <= first <= last <= len(lines), f"invalid rubric range for {uid}")
            evidence = dict(path=path, start=first, end=last, sha256=sha("\n".join(lines[first-1:last]).encode()))
        else:
            check(not file.exists(), "missing-file probe exists in fixed source")
            evidence = dict(path=path, absent=True)
        labels.append(dict(id=uid, facts=facts, evidence=evidence))
        cases.append(dict(id=uid, repo=repo, question=question, target=target, commit=commits[repo], expected=expected))
    write_json(scoring / "supplement-labels.json", labels)
    ids = {row["id"] for row in formal}
    write_json(scoring / "formal-references.json", [r for r in read(B01 / "scoring/references.json") if r["id"] in ids])
    write_json(scoring / "formal-worksheets.json", [r for r in read(B01 / "scoring/worksheets.json") if r["id"] in ids])
    write_json(home / "questions.json", dict(smoke=smoke, formal=formal, supplement=cases))
    write_json(home / "sources.json", commits)
    write_json(home / "provider.json", provider)
    project = "pycode-b05-" + home.name
    admin = dict(project=project, db="pycode_test", password=secrets.token_hex(18), account_password=secrets.token_urlsafe(18))
    write_json(home / "admin.json", admin)
    write_json(home / "manifest.json", dict(run=home.name, reference=plan["pycode_reference"], initial_reasoning=reasoning,
        model=MODEL, api_type=provider["OPENAI_API_TYPE"], task_limits=TASK_LIMITS,
        source_commits=commits, fixture_egress="worker only", question_count=24, supplemental_count=len(cases)))
    (home / "empty.env").touch()
    value = stack(project, admin["password"], secrets.token_urlsafe(36), 4)
    services = value["services"]
    del services["mock"], services["ingress"], value["networks"]["host_access"]
    value["networks"]["egress"] = {}

    def mount(path, target, writable=False):
        return dict(type="bind", source=path.as_posix(), target=target, read_only=not writable)

    source_mounts = [mount(B01 / "build/source", "/fixtures/public"),
                     mount(B01 / "smoke/source", "/fixtures/project"), mount(home / "sources.json", "/b05/sources.json")]
    services["beat"] = dict(services["worker"])
    for service, role in (("backend", "api"), ("worker", "worker"), ("beat", "beat")):
        entry = services[service]
        entry["depends_on"] = {key: config for key, config in entry["depends_on"].items() if key != "mock"}
        entry["environment"] = entry["environment"] | TASK_LIMITS | dict(
            B05_ISOLATED="true", B05_PROJECT=project, OPENAI_MODEL=MODEL, PYCODE_RATE_AGENT_REQUESTS="150")
        entry["volumes"] = [*entry["volumes"], mount(ROOT / "eval/tools/b05_system.py", "/b03/b05_system.py"),
                            *source_mounts]
        entry["command"] = ["python", "-m", "b05_system", role]
    worker = services["worker"]
    worker["environment"]["B05_THINKING"] = reasoning
    worker["volumes"] = [*worker["volumes"], mount(home / "provider.json", "/b05-provider.json"),
                          mount(home / "provider", "/b05/provider", True),
                          mount(home / "provider-state", "/b05/state", True)]
    (home / "provider-state").mkdir()
    worker["networks"] = ["default", "egress"]
    worker["mem_limit"] = "2560m"
    services["backend"]["mem_limit"] = "1024m"
    runner_env = dict(PYTHONPATH="/bench/eval/tools:/app:/bench", PYTHONDONTWRITEBYTECODE="1",
                      PYCODE_DOTENV_DISABLED="1", B05_RUN=home.name)
    services["runner"] = dict(image=worker["image"], pull_policy="never", profiles=["test-client"],
        entrypoint=["python", "-B", "-u", "/bench/eval/tools/b05_system_run.py"], environment=runner_env,
        volumes=[mount(ROOT / "eval/tools", "/bench/eval/tools"), mount(home, "/receipt", True)])
    write_json(home / "compose.json", value)
    print("Prepared", project, "and eight source-checked supplementary questions", flush=True)


class Lab:
    def __init__(self, home, client, db, admin):
        self.home, self.client, self.db, self.admin = home, client, db, admin

    async def api(self, method, path, actor=None, **kwargs):
        headers = dict(kwargs.pop("headers", {}))
        if actor:
            if perf_counter() - actor["login_at"] >= 2700:
                await self.login(actor)
            headers["Authorization"] = "Bearer " + actor["token"]
        return await self.client.request(method, path, headers=headers, **kwargs)

    async def login(self, actor):
        response = await self.api("POST", API + "/auth/login", json=actor["credentials"])
        check(response.status_code == 200, f"login {response.status_code}")
        actor.update(token=response.json()["access_token"], login_at=perf_counter())

    def lookup(self, task_id):
        return self.db.execute("""SELECT status, error_code, attempt_count, agent_run_id::text, snapshot_id::text,
                                created_at::text, started_at::text, finished_at::text FROM background_tasks WHERE id=%s""",
                               (task_id,)).fetchone()

    async def wait(self, task_id, timeout=1250):
        deadline = perf_counter() + timeout
        while perf_counter() < deadline:
            task = self.lookup(task_id)
            if task is not None and task["status"] in TERMINAL:
                return task
            await asyncio.sleep(1.5)
        raise TimeoutError(f"test database did not reach a terminal task state: {task_id}")

    async def actor(self, name, commit, lane=0):
        account = f"b05-{name}" if lane == 0 else f"b05-{name}-{lane + 1}"
        credentials = dict(account_name=account, password=self.admin["account_password"])
        resp = await self.api("POST", API + "/auth/register", json=credentials)
        check(resp.status_code in (201, 409), f"register {resp.status_code}")
        actor = {"credentials": credentials}
        await self.login(actor)
        resp = await self.api("GET", API + "/projects", actor)
        check(resp.is_success, f"project list {resp.status_code}")
        projects = resp.json()["projects"]
        if projects:
            project = projects[0]
        else:
            resp = await self.api("POST", API + "/projects", actor,
                json=dict(name=account, repo_url=f"https://github.com/benchmark-b05/{name}.git", branch="fixture"))
            check(resp.status_code == 201, f"project {resp.status_code}")
            project = resp.json()
        actor["url"] = API + "/projects/" + project["id"]
        if not project["current_snapshot_id"]:
            resp = await self.api("POST", actor["url"] + "/index", actor, headers={"Idempotency-Key": "b05-index"})
            check(resp.status_code == 202, f"index {resp.status_code}")
            index_id = resp.json()["task_id"]
            task = await self.wait(index_id)
            check(task["status"] == "completed", f"index task failed: {name} {task['error_code']}")
            project = (await self.api("GET", actor["url"], actor)).json()
        actor["snapshot"] = project["current_snapshot_id"]
        snapshot = self.db.execute("SELECT status,commit_sha FROM project_snapshots WHERE id=%s",
                                   (actor["snapshot"],)).fetchone()
        check(snapshot == {"status": "ready", "commit_sha": commit}, f"source snapshot {name}")
        print("snapshot ready", name, flush=True)
        return actor

    async def question(self, case, strategy, actor, phase):
        root = self.home / phase
        tag = f"{case['id']}-{strategy}"
        dest = root / f"{tag}.json"
        if dest.is_file():
            return read(dest)
        started = perf_counter()
        headers = {"Idempotency-Key": f"{phase}-{tag}"}
        if strategy == "always-agent":
            headers["X-B05-Strategy"] = strategy
        body = dict(question=case["question"], snapshot_id=actor["snapshot"], model=MODEL)
        if case.get("target"):
            body["target"] = case["target"]
        response = await self.api("POST", actor["url"] + "/questions", actor, json=body, headers=headers)
        check(response.status_code == 202, f"submit {tag}: {response.status_code}")
        accepted = response.json()
        task = await self.wait(accepted["task_id"])
        check(task["agent_run_id"] == accepted["run_id"] and task["snapshot_id"] == actor["snapshot"],
              "database run task binding")
        url = API + "/agent-runs/" + accepted["run_id"]
        run_response = await self.api("GET", url, actor)
        trace_response = await self.api("GET", url + "/trace", actor)
        check(run_response.is_success and trace_response.is_success, "terminal API read")
        run = run_response.json()
        trace = trace_response.json()
        metadata = run["execution_metadata"]
        check(run["status"] == task["status"] and run["model"] == MODEL, "terminal status or configured model mismatch")
        answer = run.get("result")
        status = "answered" if task["status"] == "completed" and isinstance(answer, str) and answer.strip() else "failed"
        row = dict(case=case["id"], strategy=strategy, repo=case["repo"], initial=metadata.get("initial_strategy", metadata["strategy"]),
            final=metadata["strategy"], preflight=metadata.get("preflight"), expected=case.get("expected"), status=status,
            elapsed_seconds=round(perf_counter()-started, 4), task=task, run=run, trace=trace)
        temporary = dest.with_name(f"{dest.name}.{uuid4().hex}.tmp")
        write_json(temporary, row)
        temporary.replace(dest)
        print(phase, tag, row["initial"], row["final"], status, task["error_code"], row["elapsed_seconds"], flush=True)
        return row


async def execute(phase):
    import httpx
    import psycopg
    from psycopg.rows import dict_row

    home = Path("/receipt")
    admin = read(home / "admin.json")
    check(admin["project"] == "pycode-b05-" + os.environ["B05_RUN"], "isolated project identity")
    questions = read(home / "questions.json")
    (home / phase).mkdir(exist_ok=True)
    async with httpx.AsyncClient(base_url="http://backend:8000", timeout=60, trust_env=False) as client:
        r = await client.get("/b05/fixture")
        check(r.is_success and r.json() == {"project": admin["project"], "model": MODEL}, "isolated HTTP marker")
        r = await client.get("/ready")
        check(r.is_success and all(r.json()["checks"].values()), "database and Redis readiness")
        with psycopg.connect(host="postgres", user="b03", dbname=admin["db"], password=admin["password"],
                             autocommit=True, row_factory=dict_row) as db:
            lab = Lab(home, client, db, admin)
            if phase == "audit":
                state = db.execute("""
                    SELECT
                       (SELECT count(*) FROM background_tasks WHERE status IN ('queued','running')) AS active_tasks,
                       (SELECT count(*) FROM agent_runs WHERE status IN ('queued','running')) AS active_runs,
                       (SELECT count(*) FROM background_tasks WHERE task_type='agent_run') AS question_tasks,
                       (SELECT count(*) FROM agent_runs WHERE model='hy4') AS hy4_runs,
                       (SELECT count(*) FROM agent_runs WHERE status='completed' AND length(trim(coalesce(result,'')))>0)
                           AS answered_runs,
                       (SELECT count(*) FROM background_tasks t JOIN agent_runs r ON r.id=t.agent_run_id
                        WHERE t.status<>r.status OR t.snapshot_id IS DISTINCT FROM r.snapshot_id
                        OR t.project_id IS DISTINCT FROM r.project_id) AS task_run_mismatches,
                       (SELECT count(*) FROM agent_runs r WHERE NOT EXISTS
                        (SELECT 1 FROM background_tasks t WHERE t.agent_run_id=r.id)) AS orphan_runs,
                       (SELECT count(*) FROM projects WHERE current_snapshot_id IS NOT NULL) AS ready_projects
                    """).fetchone()
                write_json(home / "db-audit.json", state)
                print(json.dumps(state), flush=True)
                check(not (state["active_tasks"] or state["active_runs"] or state["task_run_mismatches"]),
                      "B05 database did not reconcile")
                return
            if phase == "seed":
                seeds = {r["repo"].rsplit("/", 1)[-1]: r["commit"] for r in questions["formal"]
                         if r["repo"].rsplit("/", 1)[-1] != "flask"}
                await asyncio.gather(*(lab.actor(name, commit) for name, commit in seeds.items()))
                return
            case_group = "formal" if phase.startswith("batch") else "smoke" if phase.startswith("smoke") else phase
            cases = questions[case_group]
            if phase.startswith("batch"):
                cases = [row for row in cases if row["batch"] == int(phase[-1])]
            if phase.startswith("batch"):
                rubric = read(home / "scoring/formal-rubric.json")["cases"]
                check(set(rubric) == {r["id"] for r in questions["formal"]}
                      and all(r["facts"] and r["evidence"] for r in rubric.values()),
                      "freeze all formal necessary facts before paid execution")
            groups, per_repo = {}, Counter()
            for case in cases:
                repo = case["repo"].rsplit("/", 1)[-1]
                lane = per_repo[repo] % 2 if phase == "supplement" else 0
                groups.setdefault((repo, lane), []).append(case)
                per_repo[repo] += 1

            async def run_repo(repo, lane, members):
                actor = await lab.actor(repo, members[0]["commit"], lane)
                for index, item in enumerate(members):
                    order = item.get("order") or (["auto", "always-agent"] if index % 2 == 0 else ["always-agent", "auto"])
                    if phase.startswith("smoke") and repo == "pycode":
                        order = ["always-agent", "auto"] if phase == "smoke-main" else ["auto", "always-agent"]
                    for strategy in order:
                        if (home / "provider-state/stop.json").is_file():
                            return
                        await lab.question(item, strategy, actor, phase)

            outcomes = await asyncio.gather(*(run_repo(name, lane, members) for (name, lane), members in groups.items()),
                                            return_exceptions=True)
            for outcome in outcomes:
                if isinstance(outcome, BaseException):
                    raise outcome
            active = db.execute("SELECT count(*) AS n FROM background_tasks WHERE status IN ('queued','running')").fetchone()["n"]
            print(phase, "active tasks", active, flush=True)
            check(active == 0, "database did not drain")


def summarize(home):
    manifest = read(home / "manifest.json")
    phases = {}
    for phase, planned in (("smoke", 4), ("smoke-main", 4), ("supplement", 16), ("batch1", 24), ("batch2", 24)):
        rows = []
        for path in sorted((home / phase).glob("*.json")):
            r = read(path)
            provider = home / "provider" / r["run"]["id"]
            responses = [read(p) for p in provider.glob("*.response.json")]
            use = [packet["usage"] for packet in responses if packet.get("usage") is not None]
            cached = [(record.get("prompt_tokens_details") or record.get("input_tokens_details") or {}).get("cached_tokens")
                      for record in use]
            failure = next((item["payload"] for item in reversed(r["trace"]["events"])
                            if item["event_type"] == "run_failed"), {})
            rows.append({key: r[key] for key in ("case", "repo", "strategy", "initial", "final", "status", "expected", "elapsed_seconds")}
              | dict(db_status=r["task"]["status"], error=r["task"]["error_code"],
                     trace_failure_stage=failure.get("stage"), trace_failure_code=(failure.get("error") or {}).get("code"),
                     preflight_reasons=(r["preflight"] or {}).get("reasons", []),
                     requests=len(list(provider.glob("*.request.json"))), usage_known=len(use),
                     provider_profiles=sorted({p.get("profile", "default") for p in responses}),
                     cached_input_tokens=sum(value for value in cached if type(value) is int),
                     cache_usage_known=sum(type(value) is int for value in cached),
                     input_tokens=sum(usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0 for usage in use),
                     output_tokens=sum(usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0 for usage in use)))
        phases[phase] = dict(planned=planned, tasks=len(rows), statuses=dict(Counter(row["status"] for row in rows)),
            routes=dict(Counter(f"{row['strategy']}:{row['initial']}->{row['final']}" for row in rows)),
            strategy_metrics={}, rows=rows)
        for strategy in dict.fromkeys(row["strategy"] for row in rows):
            arm = [row for row in rows if row["strategy"] == strategy]
            metrics = phases[phase]["strategy_metrics"]
            metrics[strategy] = {k: sum(r[k] for r in arm) for k in
                                 ("requests", "usage_known", "input_tokens", "output_tokens", "cached_input_tokens",
                                  "cache_usage_known")}
            metrics[strategy]["median_elapsed_seconds"] = round(median(r["elapsed_seconds"] for r in arm), 4)
    requests = [read(path) for path in (home / "provider").glob("*/*.request.json")]
    responses = [read(path) for path in (home / "provider").glob("*/*.response.json")]
    result = dict(manifest=manifest, phases=phases, embedding_calls=0, total_requests=len(requests),
                  total_provider_responses=len(responses),
                  requests_with_output_cap=sum(bool(row["has_output_cap"]) for row in requests),
                  provider_models=dict(Counter(row["model"] for row in responses if row.get("model"))),
                  provider_http_statuses=dict(Counter(str(row["status"]) for row in responses if row["status"] is not None)))
    audit = home / "db-audit.json"
    if audit.is_file():
        result["database"] = read(audit)
    if (home / "scoring/formal-rubric.json").is_file():
        from b05_review import aggregate, samples

        quality = aggregate(home, samples(home, ("supplement", "batch1", "batch2")))
        result["quality"] = quality
        result["formal_strategy_totals"], result["formal_failure_codes"] = formal_totals(phases, quality)
    return result


def formal_totals(phases, quality):
    names = ("batch1", "batch2")
    rows = [row for phase in names for row in phases[phase]["rows"]]
    totals = {}
    for strategy in dict.fromkeys(row["strategy"] for row in rows):
        arm = [row for row in rows if row["strategy"] == strategy]
        stats = {key: sum(row[key] for row in arm) for key in
                 ("requests", "usage_known", "input_tokens", "output_tokens", "cached_input_tokens", "cache_usage_known")}
        stats["returned_answers"] = sum(row["status"] == "answered" for row in arm)
        grades = [quality["groups"].get(f"{phase}/{strategy}", {}) for phase in names]
        if not any(grade.get("review_pending") for grade in grades):
            stats["quality_success"] = sum(grade.get("quality_success", 0) for grade in grades)
        stats["end_to_end_median_seconds"] = round(median(row["elapsed_seconds"] for row in arm), 3)
        stats["by_repo"] = {repo: sum(row["repo"] == repo and row["status"] == "answered" for row in arm)
                            for repo in sorted({row["repo"] for row in arm})}
        if stats["usage_known"] and stats["cache_usage_known"] == stats["usage_known"]:
            # Hy4 on-demand list price from TokenHub, in CNY per million tokens.
            cached = stats["cached_input_tokens"]
            cost = (6 * (stats["input_tokens"] - cached) + .3 * cached + 18 * stats["output_tokens"]) / 1e6
            stats["catalog_known_usage_cny"] = round(cost, 6)
            stats["catalog_cost_partial"] = stats["usage_known"] < stats["requests"]
            if stats.get("quality_success"):
                stats["catalog_known_usage_cny_per_success"] = round(cost / stats["quality_success"], 6)
        totals[strategy] = stats
    return totals, dict(Counter(row["trace_failure_code"] or "unspecified" for row in rows if row["status"] == "failed"))


def main():
    if os.environ.get("B05_RUN"):
        ap = argparse.ArgumentParser(description=__doc__)
        ap.add_argument("phase", choices=("seed", "smoke", "smoke-main", "supplement", "batch1", "batch2", "audit"))
        asyncio.run(execute(ap.parse_args().phase))
        return
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", required=True)
    ap.add_argument("--reasoning", choices=("default", "no_think"), default="default")
    ap.add_argument("phase", choices=("prepare", "summary"))
    args = ap.parse_args()
    check(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,35}", args.run), "B05 run ID")
    home = B05 / args.run
    subprocess.run(["git", "check-ignore", "-q", str(home / "compose.json")], cwd=ROOT, check=True)
    if args.phase == "prepare":
        prepare(home, args.reasoning)
    else:
        print(json.dumps(summarize(home), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
