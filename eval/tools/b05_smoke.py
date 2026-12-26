"""Prepare the B05 sample and run its four explicitly authorized smoke tasks."""
import argparse
from collections import Counter
import json
import os
import re
import socket
import subprocess
from time import perf_counter
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx

from b01_index import BASE, PLAN, ROOT, block, check, context, sha, verify, write_json
from backend.app.core.run_metadata import preflight_execution, question_metadata
from pycode.agent.budget import ExecutionBudget, ExecutionLimits, ExecutionStopped
from pycode.chunks import SnapshotBinding
from pycode.engine import PyCodeEngine
from pycode.question import route_question


B01 = BASE / "20261223-offline-05"
B05 = ROOT / "tests/benchmarks/B05"
REQUEST_LIMIT = 24
MAX_OUTPUT = 2048
LIMITS = ExecutionLimits(max_model_calls=6, max_query_embeddings=0)
ENGINE = PyCodeEngine()


def read(path):
    return json.loads(path.read_bytes())


def repo_name(case):
    return case["repo"].rsplit("/", 1)[-1]


def load_snapshot(name, commit, *, verify_sources=False):
    base = B01 / ("smoke" if name == "pycode" else "build")
    receipt = read(base / f"{name}.json")
    check(receipt["status"] == "validated" and receipt["commit"] == commit, "B01 snapshot commit")
    root = base / "source" / name
    artifacts = base / "artifacts" / name
    if verify_sources:
        verify(root, read(base / f"{name}-inventory.json"))
    for file, signature in receipt["artifacts"].items():
        check(sha((artifacts / file).read_bytes()) == signature["sha256"], "B01 artifact digest")
    settings = read(B01 / "build/config.json")
    settings["retrieval"]["mode"] = "keyword"
    return context(root, artifacts, SnapshotBinding(**receipt["binding"]), settings), artifacts / "graph.json"


def select_cases(plan):
    def split(name):
        path = B01 / f"inference/{name}.jsonl"
        rows = [json.loads(raw) for raw in path.read_bytes().splitlines()]
        check(all(row["split"] == name for row in rows), "B01 question split")
        return {row["id"]: row for row in rows}

    all_qa = split("qa_test")
    check(len(all_qa) == 48, "B01 QA split count")
    final = []
    for repo in plan["repositories"]:
        name = repo["repo"].rsplit("/", 1)[-1]
        for offset, line in enumerate(repo["lines"]["qa_test"][:6]):
            case = all_qa[f"{name}-{line:02d}"]
            check(case["repo"] == repo["repo"] and case["commit"] == repo["source_commit"], "QA freeze binding")
            final.append(dict(case, batch=1 + offset // 3,
                order=["auto", "always-agent"] if offset % 2 == 0 else ["always-agent", "auto"]))
    probes = [split("development")["flask-08"],
              dict(id="pycode-fast-file", repo="pycode", commit=plan["pycode_reference"],
                   question="请解释 pycode/parser.py", split="probe")]
    return final, probes


def route(case, ctx, strategy):
    natural = route_question(case["question"])
    if strategy == "always-agent":
        return {"initial": "agent", "final": "agent", "preflight": None}, None, None
    check(strategy == "auto", "supported strategy")
    snap = SimpleNamespace(project_id=ctx.binding.project_id, id=ctx.binding.snapshot_id,
                           commit_sha=ctx.binding.commit_sha)
    _, decision = question_metadata(snap, natural, None)
    preflight = None
    if natural.strategy == "fast":
        preflight = ENGINE.prepare_question(case["question"], decision, ctx)
        decision = preflight_execution(decision, preflight.summary())
    return dict(initial=natural.strategy, final=decision["strategy"],
                preflight=preflight.summary() if preflight else None), decision, preflight


class ProviderHalt(BaseException):
    """A transport or accounting failure stops all subsequent paid requests."""


class MeteredChat:
    def __init__(self, client, url, model, directory, *, limit):
        check(type(limit) is int and 1 <= limit <= REQUEST_LIMIT, "request approval boundary")
        self.client, self.url, self.model = client, url, model
        self.directory, self.limit = directory, limit
        self.calls = 0
        self.task = None
        self.halt = None

    def generate(self, prompt):
        return self.generate_bounded(prompt, timeout_seconds=120)

    def generate_bounded(self, prompt, *, timeout_seconds):
        if self.halt or self.calls >= self.limit:
            raise ProviderHalt(self.halt or "request_limit")
        self.calls += 1
        prefix = f"{self.calls:03d}"
        body = dict(model=self.model, messages=[dict(role="user", content=prompt)],
                    max_tokens=MAX_OUTPUT, stream=False)
        write_json(self.directory / f"{prefix}-request.json", dict(task=self.task,
                   model=self.model, prompt_sha256=sha(prompt.encode()), max_output=MAX_OUTPUT))
        started = perf_counter()
        receipt = dict(task=self.task, sequence=self.calls, status=None, usage=None,
                       response_model=None, request_id=None, finish_reason=None)
        try:
            timeout = min(120, timeout_seconds)
            response = self.client.post(self.url, json=body, timeout=httpx.Timeout(timeout, connect=min(10, timeout)))
            receipt.update(status=response.status_code, request_id=response.headers.get("x-request-id"))
            if not response.is_success:
                self.halt = f"http_{response.status_code}"
                raise ProviderHalt(self.halt)
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("unexpected response envelope")
            receipt.update(response_model=data.get("model"), request_id=receipt["request_id"] or data.get("id"))
            usage = data.get("usage")
            if not isinstance(usage, dict) or any(type(usage.get(k)) is not int or usage[k] < 0
                                                  for k in ("prompt_tokens", "completion_tokens")):
                self.halt = "missing_usage"
                raise ProviderHalt(self.halt)
            receipt["usage"] = usage
            choice = data["choices"][0]
            receipt["finish_reason"] = choice.get("finish_reason")
            answer = choice["message"].get("content")
            return answer if isinstance(answer, str) else ""
        except httpx.RequestError as exc:
            self.halt = type(exc).__name__
            raise ProviderHalt(self.halt) from None
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            self.halt = "invalid_response"
            raise ProviderHalt(self.halt) from None
        finally:
            receipt.update(elapsed_seconds=round(perf_counter() - started, 4), transport_halt=self.halt)
            write_json(self.directory / f"{prefix}-response.json", receipt)


def execute(case, ctx, graph, strategy, model):
    started = perf_counter()
    budget = ExecutionBudget(LIMITS, binding=ctx.binding)
    budget.retrieval_context = ctx
    row = dict(case=case["id"], commit=case["commit"], strategy=strategy, status="failed", answer=None)
    trace = []

    def observe(kind, event):
        trace.append(dict(kind=kind, type=event.event_type, data=event.data))

    try:
        with budget.activate():
            row["route"], decision, pre = route(case, ctx, strategy)
            if row["route"]["final"] == "fast":
                output = ENGINE.answer_question(ctx.root, case["question"], decision=decision,
                    retrieval_context=ctx, preflight=pre, llm_client=model, trace_observer=observe)
                row["evidence"] = [item.reference() for item in output.retrieval.items]
            else:
                output = ENGINE.run_agent(ctx.root, case["question"], graph_path=graph, retrieval_context=ctx,
                    initial_evidence=pre.initial_evidence if pre else None, llm_client=model,
                    enable_memory=False, enable_memory_extraction=False, trace_observer=observe)
                row.update(tool_count=len(output.tool_results), verification=output.verification)
            row.update(answer=output.answer, stop_reason=str(output.stop_reason))
            if output.ok and isinstance(output.answer, str) and output.answer.strip():
                row["status"] = "completed"
            elif not output.answer and row["stop_reason"] == "final":
                row["stop_reason"] = "empty_answer"
    except ExecutionStopped as exc:
        row["stop_reason"] = exc.reason
    except ProviderHalt as exc:
        row["stop_reason"] = str(exc)
    return row | dict(budget=budget.snapshot(), trace=trace, elapsed_seconds=round(perf_counter() - started, 4))


def fixture_response(request):
    payload = json.loads(request.content)
    check(payload["max_tokens"] == MAX_OUTPUT, "output cap passed to transport")
    prompt = payload["messages"][0]["content"]
    if prompt.startswith("You are the PyCode LLM Planner."):
        answer = json.dumps([dict(tool="retrieve_context", arguments={"question": "parse Python"},
                                  reason="locate source", required=False)])
    elif prompt.startswith("You are the PyCode LLM Next-Action Planner."):
        answer = json.dumps(dict(action_type="final_answer", final_answer="Offline fixture.", reason="fixture"))
    else:
        answer = "Offline fixture."
    return httpx.Response(200, json=dict(id="offline", model="fixture",
        usage=dict(prompt_tokens=10, completion_tokens=4),
        choices=[dict(finish_reason="stop", message={"content": answer})]))


def execute_probes(home, phase, probes, client, url, model):
    destination = home / phase
    # A completed or interrupted phase cannot be replayed with the same ID.
    destination.mkdir()
    requests = destination / "requests"
    requests.mkdir()
    meter = MeteredChat(client, url, model, requests, limit=REQUEST_LIMIT)
    for index, case in enumerate(probes):
        ctx, graph = load_snapshot(repo_name(case), case["commit"])
        order = ("auto", "always-agent") if index == 0 else ("always-agent", "auto")
        for strategy in order:
            if meter.halt or meter.calls >= meter.limit:
                return
            meter.task = f"{case['id']}-{strategy}"
            before = meter.calls
            row = execute(case, ctx, graph, strategy, meter)
            write_json(destination / f"{meter.task}.json", row | {"requests": meter.calls - before})
            print(phase, meter.task, row["status"], row.get("stop_reason"), meter.calls - before, flush=True)


def verify_meter(home):
    prepared = home / "guard-check"
    prepared.mkdir()
    url = "https://mock.invalid/chat/completions"
    with httpx.Client(transport=httpx.MockTransport(fixture_response)) as client:
        meter = MeteredChat(client, url, "fixture", prepared, limit=1)
        meter.generate("cap verification")
        try:
            meter.generate("must be rejected before the transport")
        except ProviderHalt as exc:
            check(str(exc) == "request_limit" and meter.calls == 1, "request limit receipt")
        else:
            raise ValueError("request cap was not enforced")

    responses = {"http_429": (429, {"error": "fixture quota"}),
                 "missing_usage": (200, {"id": "fixture", "choices": []})}
    for reason, (status, body) in responses.items():
        folder = prepared / reason
        folder.mkdir()
        transport = httpx.MockTransport(lambda _: httpx.Response(status, json=body))
        with httpx.Client(transport=transport) as client:
            meter = MeteredChat(client, url, "fixture", folder, limit=2)
            for _ in range(2):
                try:
                    meter.generate("verify provider halt")
                except ProviderHalt as exc:
                    check(str(exc) == reason and meter.calls == 1, "provider halt receipt")
                else:
                    raise ValueError("missing halt after quota or usage failure")
    write_json(prepared / "transport-halts.json", {reason: True for reason in responses})


def prepare(home, plan):
    socket.socket.connect = socket.socket.connect_ex = block
    formal, probes = select_cases(plan)
    home.mkdir(parents=True)
    write_json(home / "selection.json", dict(formal=formal, probes=probes))
    scoring = home / "scoring"
    scoring.mkdir()
    ids = {case["id"] for case in formal}
    sheets = [row for row in read(B01 / "scoring/worksheets.json") if row["id"] in ids]
    references = [row for row in read(B01 / "scoring/references.json") if row["id"] in ids]
    check(len(sheets) == len(references) == len(ids) == 24, "QA scoring sheets")
    write_json(scoring / "worksheets.json", sheets)
    write_json(scoring / "references.json", references)
    print("Selected 24 QA cases and 4 smoke tasks", flush=True)
    rows = []
    for name in dict.fromkeys(map(repo_name, formal + probes)):
        cases = [case for case in formal + probes if repo_name(case) == name]
        ctx, _ = load_snapshot(name, cases[0]["commit"], verify_sources=True)
        for case in cases:
            route_row, _, _ = route(case, ctx, "auto")
            rows.append(dict(case=case["id"], split=case["split"], **route_row))
        print("Verified snapshot and offline routing", name, len(cases), flush=True)
    write_json(home / "offline-routes.json", rows)
    with httpx.Client(transport=httpx.MockTransport(fixture_response)) as client:
        execute_probes(home, "offline", probes, client, "https://mock.invalid/chat/completions", "fixture")
    outputs = [read(p) for p in (home / "offline").glob("*.json")]
    check(len(outputs) == 4 and all(r["status"] == "completed" for r in outputs), "offline smoke")
    check({r["route"]["final"] for r in outputs} == {"fast", "agent"}, "offline strategy coverage")
    verify_meter(home)
    write_json(home / "ready.json", dict(reference=plan["pycode_reference"], formal_questions=24,
        smoke_tasks=4, request_limit=REQUEST_LIMIT, max_output_tokens=MAX_OUTPUT,
        task_request_limit=LIMITS.max_model_calls, selection_sha256=sha((home / "selection.json").read_bytes()),
        formal_rubrics_frozen=False, embedding_calls=0))


def live(home):
    from dotenv import dotenv_values

    ready = read(home / "ready.json")
    selection = home / "selection.json"
    check(sha(selection.read_bytes()) == ready["selection_sha256"], "frozen smoke selection")
    probes = read(selection)["probes"]
    check([case["id"] for case in probes] == ["flask-08", "pycode-fast-file"], "authorized probes")
    config = dotenv_values(ROOT / ".env", interpolate=False)
    key = os.environ.get("OPENAI_API_KEY", config.get("OPENAI_API_KEY"))
    base = os.environ.get("OPENAI_BASE_URL", config.get("OPENAI_BASE_URL"))
    model = os.environ.get("OPENAI_MODEL", config.get("OPENAI_MODEL"))
    api = os.environ.get("OPENAI_API_TYPE", config.get("OPENAI_API_TYPE"))
    url = urlsplit(base or "")
    check(key and model and api == "chat" and url.scheme == "https" and
          url.hostname == "tokenhub.tencentmaas.com" and not (url.username or url.password or url.query or url.fragment),
          "configured TokenHub Chat smoke endpoint")
    endpoint = base.rstrip("/") + "/chat/completions"
    with httpx.Client(headers={"Authorization": f"Bearer {key}"}, transport=httpx.HTTPTransport(retries=0),
                      follow_redirects=False, trust_env=False) as client:
        execute_probes(home, "live", probes, client, endpoint, model)


def summarize(home):
    result = read(home / "ready.json")
    routes = read(home / "offline-routes.json")
    eligible = [r for r in routes if r["split"] == "qa_test"]
    result["formal_offline_routes"] = dict(Counter(f"{r['initial']}->{r['final']}" for r in eligible))
    qt03 = read(ROOT / "tests/fixtures/q_t03/questions.json")["cases"]
    result["qt03_initial_routes"] = {
        split: dict(Counter(route_question(case["question"]).strategy
                           for case in qt03 if case["split"] == split))
        for split in ("development", "validation")
    }
    result["formal_tasks_executed"] = 0
    result["offline_smoke_passed"] = sum(read(p)["status"] == "completed" for p in (home / "offline").glob("*.json"))
    checks = home / "guard-check/transport-halts.json"
    if checks.is_file():
        result["offline_transport_halts"] = read(checks)
    live_dir = home / "live"
    requests = len(list((live_dir / "requests").glob("*-request.json")))
    receipts = [read(p) for p in (live_dir / "requests").glob("*-response.json")]
    tasks = []
    for path in sorted(live_dir.glob("*.json")):
        row = read(path)
        packets = [p for p in receipts if p["task"] == path.stem]
        use = [p["usage"] for p in packets if p["usage"] is not None]
        tasks.append({key: row[key] for key in ("case", "strategy", "status", "stop_reason", "requests", "elapsed_seconds")}
            | dict(route=row.get("route", {}).get("final"), metered_requests=len(use),
                   input_tokens=sum(u["prompt_tokens"] for u in use),
                   output_tokens=sum(u["completion_tokens"] for u in use),
                   finish_reasons=dict(Counter(p["finish_reason"] or "unknown" for p in packets))))
    result["live"] = dict(requests=requests, responses=len(receipts),
        usage_known=sum(p["usage"] is not None for p in receipts), tasks=tasks,
        http_statuses=dict(Counter(str(p["status"]) for p in receipts if p["status"] is not None)),
        length_responses=sum(p["finish_reason"] == "length" for p in receipts),
        response_models=sorted({p["response_model"] for p in receipts if p["response_model"]}),
        halts=dict(Counter(p["transport_halt"] for p in receipts if p["transport_halt"])))
    use = [p["usage"] for p in receipts if p["usage"] is not None]
    result["live"]["known_usage"] = dict(input_tokens=sum(u["prompt_tokens"] for u in use),
        output_tokens=sum(u["completion_tokens"] for u in use))
    for field, category, key in (("cached_input_tokens", "prompt_tokens_details", "cached_tokens"),
                                  ("reasoning_tokens", "completion_tokens_details", "reasoning_tokens")):
        counts = [(u.get(category) or {}).get(key) for u in use if u.get(category) is None
                  or isinstance(u[category], dict)]
        valid = [count for count in counts if type(count) is int and count >= 0]
        result["live"]["known_usage"][field] = dict(tokens=sum(valid), with_field=len(valid))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("stage", choices=("prepare", "live-smoke", "summary"))
    parser.add_argument("--authorize-requests", type=int)
    args = parser.parse_args()
    check(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,35}", args.run), "B05 run ID")
    home = B05 / args.run
    subprocess.run(["git", "check-ignore", "-q", str(home / "ready.json")], cwd=ROOT, check=True)
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    plan = read(PLAN)
    subprocess.run(["git", "diff", "--quiet", plan["pycode_reference"], "--", "pycode", "backend"], cwd=ROOT, check=True)
    if args.stage == "prepare":
        prepare(home, plan)
    elif args.stage == "live-smoke":
        check(args.authorize_requests == REQUEST_LIMIT, "explicit approval of the 24-request smoke ceiling required")
        live(home)
    else:
        print(json.dumps(summarize(home), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
