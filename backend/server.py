#
# Agent Studio server — the API behind the editor UI (frontend/).
#
#   • Agents: CRUD + version history (every save is a version, like commits)
#   • Test calls: WebRTC offer endpoint that runs bot.run_bot on the agent open
#     in the editor (even unsaved), streams the live node, and records the call
#   • Copilot: build/edit agents from natural language, review calls into issues,
#     fix issues, and verify changes with simulated calls (scenarios = tests)
#
# Run:  uv run python server.py   then open http://localhost:7860
#

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from pydantic import BaseModel

load_dotenv(Path(__file__).parent / ".env", override=True)

from agent_builder import AgentBuilder, AgentConfig, lint  # noqa: E402
from copilot.scenarios import annotate_admission, clean_requirements, materialize
from copilot import author, reviewer, simulator  # noqa: E402
from copilot.autopilot import autopilot  # noqa: E402
from copilot.diff import diff_configs, is_empty  # noqa: E402
from store import Store, new_id, now  # noqa: E402

store = Store()
_llm = None


def get_llm():
    """Lazily create the LLM client so the editor works without an API key."""
    global _llm
    if _llm is None:
        if not os.environ.get("OPENAI_API_KEY"):
            raise HTTPException(400, "OPENAI_API_KEY is not set in backend/.env: the Copilot needs it.")
        from copilot.llm import OpenAILLM
        _llm = OpenAILLM()
    return _llm


def set_llm(llm) -> None:  # used by tests
    global _llm
    _llm = llm


# ---------------------------------------------------------------------------
# WebRTC test calls
# ---------------------------------------------------------------------------
_webrtc_handler = None


def _get_webrtc_handler():
    global _webrtc_handler
    if _webrtc_handler is None:
        from pipecat.transports.smallwebrtc.request_handler import SmallWebRTCRequestHandler
        _webrtc_handler = SmallWebRTCRequestHandler()
    return _webrtc_handler


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    if _webrtc_handler is not None:
        await _webrtc_handler.close()


app = FastAPI(title="Prosper Agent Studio", lifespan=lifespan)


def _agent_or_404(agent_id: str) -> dict:
    agent = store.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    return agent


def _current(agent: dict) -> dict:
    return agent["versions"][-1]["config"]


def _check(config: dict) -> list[dict]:
    try:
        cfg = AgentConfig.from_dict(config)
    except (KeyError, TypeError) as e:
        return [{"level": "error", "message": f"Malformed agent: missing field {e}", "node": None, "edge": None}]
    return [i.to_dict() for i in lint(cfg)]


def _agent_view(agent: dict) -> dict:
    """Agent as the UI wants it: current config + history without old configs' bodies."""
    return {
        **{k: v for k, v in agent.items() if k != "versions"},
        "config": _current(agent),
        "version": agent["versions"][-1]["version"],
        "versions": [{k: v for k, v in ver.items() if k != "config"} for ver in agent["versions"]],
        "lint": _check(_current(agent)),
    }


# ---- health -----------------------------------------------------------------
@app.get("/api/health")
def health():
    return {
        "openai": bool(os.environ.get("OPENAI_API_KEY")),
        "elevenlabs": bool(os.environ.get("ELEVENLABS_API_KEY")),
    }


# ---- agents -----------------------------------------------------------------
BLANK_AGENT = {
    "name": "New agent",
    "persona": "You are a warm, efficient assistant for a healthcare clinic. Your responses are spoken aloud, so avoid emojis, lists, or anything that can't be read out. Keep replies to one or two short sentences. Always use an available function to move the conversation forward.",
    "initial_node": "greeting",
    "voice_id": "21m00Tcm4TlvDq8ikWAM",
    "model": "gpt-4.1-mini",
    "nodes": [
        {"name": "greeting", "task_messages": [{"role": "developer", "content": "Greet the caller and ask how you can help."}],
         "edges": [{"function": "finish", "description": "Call when the caller has nothing else to ask.", "target": "goodbye", "properties": {}, "required": []}]},
        {"name": "goodbye", "task_messages": [{"role": "developer", "content": "Thank the caller and say goodbye."}], "end": True},
    ],
}


class CreateAgent(BaseModel):
    name: Optional[str] = None
    guidelines: str = ""
    config: Optional[dict] = None


class SaveAgent(BaseModel):
    config: Optional[dict] = None
    message: Optional[str] = None
    source: str = "manual"
    guidelines: Optional[str] = None
    positions: Optional[dict] = None
    resolves: list[str] = []          # issue ids fixed by this version


@app.get("/api/agents")
def list_agents():
    return store.list_agents()


@app.post("/api/agents")
def create_agent(body: CreateAgent):
    config = dict(body.config or BLANK_AGENT)
    if body.name:
        config["name"] = body.name
    errors = [i for i in _check(config) if i["level"] == "error"]
    if errors:
        raise HTTPException(422, errors[0]["message"])
    return _agent_view(store.create_agent(config["name"], config, body.guidelines))


@app.get("/api/agents/{agent_id}")
def get_agent(agent_id: str):
    return _agent_view(_agent_or_404(agent_id))


@app.put("/api/agents/{agent_id}")
def save_agent(agent_id: str, body: SaveAgent):
    agent = _agent_or_404(agent_id)
    if body.guidelines is not None:
        agent["guidelines"] = body.guidelines
    if body.positions is not None:
        agent["positions"] = body.positions
    if body.config is not None and not is_empty(diff_configs(_current(agent), body.config)):
        errors = [i for i in _check(body.config) if i["level"] == "error"]
        if errors:
            raise HTTPException(422, errors[0]["message"])
        store.add_version(agent, body.config, body.message or "Edited in the editor", body.source)
        if body.resolves:
            _mark_fixed(agent_id, body.resolves, agent["versions"][-1]["version"])
    else:
        store.save_agent(agent)
    return _agent_view(agent)


@app.get("/api/agents/{agent_id}/versions/{version}")
def get_version(agent_id: str, version: int):
    agent = _agent_or_404(agent_id)
    for v in agent["versions"]:
        if v["version"] == version:
            return v
    raise HTTPException(404, "Version not found")


@app.post("/api/agents/{agent_id}/restore/{version}")
def restore_version(agent_id: str, version: int):
    agent = _agent_or_404(agent_id)
    target = next((v for v in agent["versions"] if v["version"] == version), None)
    if not target:
        raise HTTPException(404, "Version not found")
    store.add_version(agent, target["config"], f"Restored version {version}", "manual")
    return _agent_view(agent)


@app.delete("/api/agents/{agent_id}")
def delete_agent(agent_id: str):
    store.delete_agent(agent_id)
    return {"ok": True}


class ValidateBody(BaseModel):
    config: dict


@app.post("/api/validate")
def validate(body: ValidateBody):
    return {"issues": _check(body.config)}


class DiffBody(BaseModel):
    old: dict
    new: dict


@app.post("/api/diff")
def diff(body: DiffBody):
    return diff_configs(body.old, body.new)


# ---- calls & issues ---------------------------------------------------------
@app.get("/api/agents/{agent_id}/calls")
def list_calls(agent_id: str):
    return store.list_calls(agent_id)


@app.get("/api/calls/{call_id}")
def get_call(call_id: str):
    call = store.get_call(call_id)
    if not call:
        raise HTTPException(404, "Call not found")
    return call


class ReviewBody(BaseModel):
    call_ids: Optional[list[str]] = None   # default: every call not reviewed yet
    force: bool = False


@app.post("/api/agents/{agent_id}/calls/review")
async def review_calls(agent_id: str, body: ReviewBody):
    agent = _agent_or_404(agent_id)
    llm = get_llm()
    calls = store.list_calls(agent_id)
    if body.call_ids:
        calls = [c for c in calls if c["id"] in body.call_ids]
    elif not body.force:
        calls = [c for c in calls if not c.get("review") and c.get("transcript")]
    versions = {v["version"]: v["config"] for v in agent["versions"]}
    sem = asyncio.Semaphore(4)

    async def one(call):
        async with sem:
            cfg = versions.get(call.get("version")) or call.get("config") or _current(agent)
            if not any(t.get("role") == "caller" for t in call.get("transcript", [])):
                # The caller never spoke (hung up during the greeting, mic issue...):
                # nothing to judge the agent on, and reviewing it only creates noise.
                call["review"] = {"summary": "The caller didn't say anything; not reviewed.",
                                  "outcome": "unresolved", "issues": [], "reviewed_at": now()}
                store.save_call(call)
                return call
            try:
                call["review"] = await reviewer.review_call(llm, call, cfg, agent.get("guidelines", ""))
                call["review"]["reviewed_at"] = now()
            except Exception as e:
                logger.exception("review failed")
                call["review_error"] = str(e)
            store.save_call(call)
            return call

    await asyncio.gather(*(one(c) for c in calls))
    if calls:
        await _recluster(agent_id, llm)
    return store.list_calls(agent_id)


def _open_issues(agent_id: str) -> list[dict]:
    return [i for c in store.list_calls(agent_id) for i in (c.get("review") or {}).get("issues", [])
            if i.get("status") == "open"]


async def _recluster(agent_id: str, llm) -> list[dict]:
    try:
        clusters = await reviewer.cluster_issues(llm, _open_issues(agent_id))
    except Exception as e:
        logger.warning(f"clustering failed: {e}")
        return []
    agent = store.get_agent(agent_id)
    agent["issue_clusters"] = clusters
    store.save_agent(agent)
    return clusters


@app.post("/api/agents/{agent_id}/issues/cluster")
async def cluster(agent_id: str):
    _agent_or_404(agent_id)
    return await _recluster(agent_id, get_llm())


def _find_issue(agent_id: str, issue_id: str) -> tuple[dict, dict]:
    call_id = issue_id.split("#")[0]
    call = store.get_call(call_id)
    if not call or call.get("agent_id") != agent_id:
        raise HTTPException(404, f"Issue {issue_id} not found")
    for iss in (call.get("review") or {}).get("issues", []):
        if iss["id"] == issue_id:
            return iss, call
    raise HTTPException(404, f"Issue {issue_id} not found")


def _mark_fixed(agent_id: str, issue_ids: list[str], version: int) -> None:
    for issue_id in issue_ids:
        try:
            _, call = _find_issue(agent_id, issue_id)
        except HTTPException:
            continue
        for iss in call["review"]["issues"]:
            if iss["id"] == issue_id:
                iss["status"] = "fixed"
                iss["fixed_in_version"] = version
        store.save_call(call)


class IssueStatus(BaseModel):
    status: str  # open | fixed | dismissed


@app.post("/api/agents/{agent_id}/issues/{issue_id}/status")
def set_issue_status(agent_id: str, issue_id: str, body: IssueStatus):
    _, call = _find_issue(agent_id, issue_id)
    for iss in call["review"]["issues"]:
        if iss["id"] == issue_id:
            iss["status"] = body.status
    store.save_call(call)
    return call


# ---- scenarios (tests) ------------------------------------------------------
class Scenario(BaseModel):
    name: str
    caller: str
    requirements: list[str] = []    # ids from the agent's requirement catalog
    assertions: list[str] = []      # written by a person: catalog texts are recognised, the rest kept as custom
    graph: dict = {}
    expected: str = ""          # legacy free text; split into assertions when no list is given
    origin: str = "manual"


@app.post("/api/agents/{agent_id}/scenarios")
def add_scenarios(agent_id: str, body: list[Scenario]):
    agent = _agent_or_404(agent_id)
    reqs = agent.get("requirements") or []
    for s in body:
        sc = _scenario_in(s.model_dump(), reqs)
        if not sc["assertions"] and not sc["graph"]:
            raise HTTPException(422, f"Scenario '{s.name}' has nothing to check: add at least one assertion.")
        agent.setdefault("scenarios", []).append({"id": new_id("scn"), **sc, "created_at": now()})
    store.save_agent(agent)
    return agent["scenarios"]


def _scenario_in(s: dict, reqs: list[dict]) -> dict:
    """Incoming scenario -> stored shape: assertions that are catalog texts become requirement ids."""
    if not reqs:
        return materialize(s, reqs)
    by_text = {r["text"]: r["id"] for r in reqs}
    ids = list(s.get("requirements") or []) + [by_text[a] for a in s.get("assertions") or [] if a in by_text]
    custom = [a for a in s.get("assertions") or [] if a not in by_text]
    return materialize({**{k: v for k, v in s.items() if k not in ("assertions", "expected")},
                        "requirements": ids, "custom": custom}, reqs)


@app.delete("/api/agents/{agent_id}/scenarios/{scenario_id}")
def delete_scenario(agent_id: str, scenario_id: str):
    agent = _agent_or_404(agent_id)
    agent["scenarios"] = [s for s in agent.get("scenarios", []) if s["id"] != scenario_id]
    store.save_agent(agent)
    return agent["scenarios"]


# ---- requirement catalog: the fixed list every test is graded against ---------
class Requirements(BaseModel):
    requirements: list[dict]


async def _ensure_requirements(agent: dict) -> list[dict]:
    """The catalog, derived from the guidelines the first time it is needed (the user reviews it in Tests)."""
    if not agent.get("requirements") and agent.get("guidelines", "").strip():
        agent["requirements"] = await reviewer.requirements_from_guidelines(get_llm(), agent["guidelines"])
        store.save_agent(agent)
    return agent.get("requirements") or []


@app.put("/api/agents/{agent_id}/requirements")
def save_requirements(agent_id: str, body: Requirements):
    """Replace the catalog. Every test is re-materialized: edit a requirement and its tests follow;
    delete one and tests lose it (a test left with nothing to check is removed)."""
    agent = _agent_or_404(agent_id)
    reqs = clean_requirements(body.requirements)
    agent["requirements"] = reqs
    kept = []
    for sc in agent.get("scenarios", []):
        m = materialize(sc, reqs)
        if m["assertions"] or m["graph"]:
            kept.append(m)
    agent["scenarios"] = kept
    store.save_agent(agent)
    return _agent_view(agent)


@app.post("/api/agents/{agent_id}/requirements/generate")
async def generate_requirements(agent_id: str):
    agent = _agent_or_404(agent_id)
    if not agent.get("guidelines", "").strip():
        raise HTTPException(400, "Add the client's guidelines first: requirements are derived from them.")
    reqs = await reviewer.requirements_from_guidelines(get_llm(), agent["guidelines"])
    return save_requirements(agent_id, Requirements(requirements=reqs))


@app.post("/api/agents/{agent_id}/scenarios/generate")
async def generate_scenarios(agent_id: str):
    agent = _agent_or_404(agent_id)
    if not agent.get("guidelines", "").strip():
        raise HTTPException(400, "Add the client's guidelines first: scenarios are derived from them.")
    reqs = await _ensure_requirements(agent)
    new = await reviewer.scenarios_from_guidelines(get_llm(), agent["guidelines"], _current(agent), reqs)
    # one test per set of requirements: skip what the suite (or this batch) already checks
    have = {frozenset(s.get("requirements") or []) for s in agent.get("scenarios", []) if s.get("requirements")}
    new = [s for s in new if not (frozenset(s["requirements"]) in have or have.add(frozenset(s["requirements"])))] \
        if reqs else new
    return add_scenarios(agent_id, [Scenario(**s, origin="guidelines") for s in new])


class RunTests(BaseModel):
    config: Optional[dict] = None          # default: current version
    scenario_ids: Optional[list[str]] = None
    compare_with_current: bool = False     # also run on the current version (before/after)
    trials: int = 1                        # runs per scenario (majority vote)
    candidates: list[dict] = []            # new tests proposed with a change: run, validated, not saved
    background: bool = False               # return a job that reports progress


@app.post("/api/agents/{agent_id}/tests/run")
async def run_tests(agent_id: str, body: RunTests):
    if body.background:
        _agent_or_404(agent_id)
        get_llm()
        return _job_view(_start_job("tests", lambda emit: _run_tests(agent_id, body, emit)))
    return await _run_tests(agent_id, body)


async def _run_tests(agent_id: str, body: RunTests, emit=None):
    agent = _agent_or_404(agent_id)
    llm = get_llm()
    scenarios = agent.get("scenarios", [])
    if body.scenario_ids:
        scenarios = [s for s in scenarios if s["id"] in body.scenario_ids]
    known = {s["name"] for s in scenarios}
    candidates = [{**_scenario_in(c, agent.get("requirements") or []), "id": f"cand{i}"} for i, c in enumerate(body.candidates)
                  if c.get("caller") and c.get("name") not in known]
    scenarios = scenarios + candidates
    if not scenarios:
        raise HTTPException(400, "No test scenarios yet. Generate them from the guidelines or from a call.")
    target = body.config or _current(agent)
    errors = [i for i in _check(target) if i["level"] == "error"]
    if errors:
        raise HTTPException(422, errors[0]["message"])
    guidelines = agent.get("guidelines", "")
    trials = max(1, min(body.trials, 5))
    compare = body.compare_with_current and body.config
    total = len(scenarios) * (2 if compare else 1)
    done = 0

    async def progress(r):
        nonlocal done
        done += 1
        if emit:
            await emit({"stage": "scenario", "message": f"{done}/{total} scenario(s) simulated"
                        + (f" ({trials} runs each)" if trials > 1 else "") + f" · last: {r['name']} "
                        + ("passed" if r["passed"] else "failed"), "done": done, "total": total})

    jobs = [simulator.run_suite(llm, target, scenarios, guidelines, trials=trials, on_result=progress)]
    if compare:
        jobs.append(simulator.run_suite(llm, _current(agent), scenarios, guidelines, trials=trials, on_result=progress))
    results = await asyncio.gather(*jobs)
    run = {
        "id": new_id("run"), "created_at": now(),
        "target": "proposal" if body.config else f"v{agent['versions'][-1]['version']}",
        "results": results[0],
        "baseline": results[1] if len(results) > 1 else None,
        "trials": trials,
    }
    annotate_admission(run, {c["id"] for c in candidates})
    agent = store.get_agent(agent_id)  # re-read: the run can take a while
    # Evidence for the suite linter from every run, proposal checks included: graph checks that failed while
    # every assertion passed (the agent was right by another path).
    evidence = agent.setdefault("graph_evidence", {})
    for r in run["results"] + (run["baseline"] or []):
        if r.get("suspect_graph") and not r.get("candidate"):
            evidence[r["scenario_id"]] = r["suspect_graph"]
    if not body.config:
        agent["last_test_run"] = run
    store.save_agent(agent)
    return run


# ---- copilot ----------------------------------------------------------------
class ChatBody(BaseModel):
    instruction: str
    config: Optional[dict] = None           # the editor's current (possibly unsaved) agent
    history: list[dict] = []
    guidelines: Optional[str] = None


@app.post("/api/agents/{agent_id}/copilot/chat")
async def copilot_chat(agent_id: str, body: ChatBody):
    agent = _agent_or_404(agent_id)
    config = body.config or _current(agent)
    guidelines = body.guidelines if body.guidelines is not None else agent.get("guidelines", "")
    reqs = await _ensure_requirements(agent)
    return await author.propose(get_llm(), body.instruction, config, guidelines, body.history, requirements=reqs)


class FixBody(BaseModel):
    issue_ids: list[str]
    config: Optional[dict] = None


@app.post("/api/agents/{agent_id}/copilot/fix")
async def copilot_fix(agent_id: str, body: FixBody):
    agent = _agent_or_404(agent_id)
    llm = get_llm()
    pairs = [_find_issue(agent_id, i) for i in body.issue_ids]
    config = body.config or _current(agent)
    guidelines = agent.get("guidelines", "")
    reqs = await _ensure_requirements(agent)
    # One regression scenario per call (not per issue): several issues from the
    # same call describe one situation, and one simulated caller covers them all.
    by_call: dict[str, tuple[dict, list[dict]]] = {}
    for iss, call in pairs:
        by_call.setdefault(call["id"], (call, []))[1].append(iss)
    merged_all = [
        (call, issues[0] if len(issues) == 1 else {
            "title": "; ".join(i["title"] for i in issues),
            "evidence": "\n".join(i.get("evidence", "") for i in issues),
            "fix": "\n".join(i.get("fix", "") for i in issues),
        })
        for call, issues in by_call.values()
    ]
    # A cause seen in many calls: a few representative calls are enough evidence
    # and regression tests; the fix still resolves every selected issue.
    merged = merged_all[:3]
    proposal, regressions = await asyncio.gather(
        reviewer.propose_fix(llm, pairs[:6], config, guidelines, reqs),
        asyncio.gather(*(reviewer.scenario_from_call(llm, call, iss, config, reqs) for call, iss in merged)),
    )
    # Regression scenarios reproduce the production calls; the Copilot's own
    # scenarios (if any) are extra. Both are offered to the user with the fix.
    # Regression tests from the real calls are the tests of a fix; the Copilot's own scenarios
    # only fill in when no call could be turned into one (they would mostly duplicate them).
    from_calls = [{**s, "origin": f"call:{call['id']}"} for s, (call, _) in zip(regressions, merged) if s.get("caller")]
    seen: set = {frozenset(s.get("requirements") or []) for s in agent.get("scenarios", []) if s.get("requirements")}
    from_calls = [s for s in from_calls  # same requirements as a test we have = same expected results: skip it
                  if not (frozenset(s.get("requirements") or []) in seen or seen.add(frozenset(s.get("requirements") or [])))]
    proposal["scenarios"] = from_calls or [{**s, "origin": "copilot"} for s in proposal.get("scenarios", [])]
    proposal["resolves"] = body.issue_ids
    return proposal


def _graph_evidence_run(agent: dict) -> dict:
    """Suspect graph checks seen in any run, as a run-shaped dict, for scenarios that still have graph checks."""
    ev = agent.get("graph_evidence") or {}
    return {"results": [{"scenario_id": sid, "suspect_graph": checks} for sid, checks in ev.items()]}


@app.post("/api/agents/{agent_id}/scenarios/review")
async def review_test_suite(agent_id: str):
    """Lint the test suite: duplicates, contradictions, untestable scenarios."""
    agent = _agent_or_404(agent_id)
    return {"findings": await reviewer.review_suite(get_llm(), agent.get("scenarios", []), agent.get("guidelines", ""),
                                                    _graph_evidence_run(agent))}


class ScenarioPatch(BaseModel):
    name: Optional[str] = None
    caller: Optional[str] = None
    requirements: Optional[list[str]] = None
    assertions: Optional[list[str]] = None
    graph: Optional[dict] = None


@app.patch("/api/agents/{agent_id}/scenarios/{scenario_id}")
def edit_scenario(agent_id: str, scenario_id: str, body: ScenarioPatch):
    agent = _agent_or_404(agent_id)
    for i, sc in enumerate(agent.get("scenarios", [])):
        if sc["id"] == scenario_id:
            changes = {k: v for k, v in body.model_dump().items() if v is not None}
            if "assertions" in changes:
                changes["expected"] = "; ".join(changes["assertions"])
            agent["scenarios"][i] = _scenario_in({**sc, **changes}, agent.get("requirements") or []) if "assertions" in changes \
                else materialize({**sc, **changes}, agent.get("requirements") or [])
            store.save_agent(agent)
            return agent["scenarios"]
    raise HTTPException(404, "Scenario not found")


# ---- background jobs (long Copilot runs report progress) --------------------
JOBS: dict[str, dict] = {}


def _start_job(kind: str, coro_fn) -> dict:
    job = {"id": new_id("job"), "kind": kind, "status": "running", "events": [], "result": None, "error": None,
           "created_at": now()}
    JOBS[job["id"]] = job

    async def emit(event: dict):
        job["events"].append({**event, "at": now()})

    async def runner():
        try:
            job["result"] = await coro_fn(emit)
            job["status"] = "done"
        except Exception as e:
            logger.exception(f"{kind} job failed")
            job["status"], job["error"] = "error", str(e)

    job["task"] = asyncio.create_task(runner())
    return job


def _job_view(job: dict) -> dict:
    return {k: v for k, v in job.items() if k != "task"}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return _job_view(job)


class AutopilotBody(BaseModel):
    agent: dict                    # the proposal to start from
    base: Optional[dict] = None    # the agent before the change (default: current version)
    scenarios: list[dict] = []     # the proposal's own new scenarios (not saved yet)
    goal: str = ""
    max_rounds: int = 3
    trials: int = 1
    # Results the user already has from "Verify" for this same proposal: reused as the
    # baseline and round 1 instead of simulating everything again.
    verified: Optional[dict] = None


@app.post("/api/agents/{agent_id}/copilot/autopilot")
async def copilot_autopilot(agent_id: str, body: AutopilotBody):
    agent = _agent_or_404(agent_id)
    llm = get_llm()
    base = body.base or _current(agent)
    errors = [i for i in _check(body.agent) if i["level"] == "error"]
    if errors:
        raise HTTPException(422, errors[0]["message"])
    known = {s["name"] for s in agent.get("scenarios", [])}
    suite = agent.get("scenarios", []) + [
        {**_scenario_in(s, agent.get("requirements") or []), "id": f"cand{i}"} for i, s in enumerate(body.scenarios) if s.get("name") not in known and s.get("caller")
    ]
    if not suite:
        raise HTTPException(400, "No test scenarios to run. Generate some from the guidelines first.")
    rounds = max(1, min(body.max_rounds, 5))
    new_ids = {s["id"] for s in suite if str(s["id"]).startswith("cand")}

    async def run_autopilot(emit):
        out = await autopilot(llm, base, body.agent, suite, agent.get("guidelines", ""), emit, max_rounds=rounds,
                              goal=body.goal, trials=max(1, min(body.trials, 5)), verified=body.verified)
        annotate_admission(out["run"], new_ids)
        return out

    job = _start_job("autopilot", run_autopilot)
    return _job_view(job)


# ---- WebRTC offer (test calls) ----------------------------------------------
class OfferBody(BaseModel):
    sdp: str
    type: str
    pc_id: Optional[str] = None
    restart_pc: Optional[bool] = None
    request_data: Optional[Any] = None
    requestData: Optional[Any] = None


async def _start_test_call(connection, request_data: dict) -> None:
    from pipecat.runner.types import SmallWebRTCRunnerArguments
    from pipecat.runner.utils import create_transport

    import bot

    agent_id = request_data.get("agent_id")
    agent = store.get_agent(agent_id) if agent_id else None
    config = request_data.get("config") or (_current(agent) if agent else None)
    if config is None:
        config = json.loads(Path(bot.AGENT_FLOW).read_text())
    builder = AgentBuilder.from_dict(config)
    saved_version = agent["versions"][-1]["version"] if agent else None
    is_draft = agent is not None and not is_empty(diff_configs(_current(agent), config))

    async def on_call_end(data: dict):
        if not agent or not data["messages"]:
            return
        transcript = data["messages"]
        store.save_call({
            "agent_id": agent["id"],
            "version": None if is_draft else saved_version,
            "config": config if is_draft else None,
            "source": "test_call",
            "caller": "Test call (you)",
            "transcript": transcript,
            "path": data["path"],
            "transitions": data["transitions"],
            "state": data["state"],
            "duration_secs": data["duration_secs"],
            "latencies": data.get("latencies", []),
        })

    runner_args = SmallWebRTCRunnerArguments(webrtc_connection=connection, body=request_data)
    runner_args.handle_sigint = False
    transport = await create_transport(runner_args, bot.transport_params)
    await bot.run_bot(transport, runner_args, builder, on_call_end=on_call_end)


@app.post("/api/offer")
async def offer(body: OfferBody):
    from pipecat.transports.smallwebrtc.request_handler import SmallWebRTCRequest

    for key in ("OPENAI_API_KEY", "ELEVENLABS_API_KEY"):
        if not os.environ.get(key):
            raise HTTPException(400, f"{key} is not set in backend/.env: test calls need it.")
    request_data = body.request_data or body.requestData or {}
    if request_data.get("config"):
        errors = [i for i in _check(request_data["config"]) if i["level"] == "error"]
        if errors:
            raise HTTPException(422, "Can't start the call: " + errors[0]["message"])
    req = SmallWebRTCRequest(sdp=body.sdp, type=body.type, pc_id=body.pc_id,
                             restart_pc=body.restart_pc, request_data=request_data)

    async def callback(connection):
        asyncio.create_task(_start_test_call(connection, request_data))

    return await _get_webrtc_handler().handle_web_request(request=req, webrtc_connection_callback=callback)


@app.patch("/api/offer")
async def ice_candidate(body: dict):
    from pipecat.transports.smallwebrtc.request_handler import IceCandidate, SmallWebRTCPatchRequest

    req = SmallWebRTCPatchRequest(pc_id=body["pc_id"],
                                  candidates=[IceCandidate(**c) for c in body.get("candidates", [])])
    await _get_webrtc_handler().handle_patch_request(req)
    return {"status": "success"}


# ---- frontend ---------------------------------------------------------------
FRONTEND = Path(__file__).parent.parent / "frontend" / "dist"
if FRONTEND.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        file = FRONTEND / path
        if path and file.is_file():
            return FileResponse(file)
        return FileResponse(FRONTEND / "index.html")


if __name__ == "__main__":
    import uvicorn

    host = os.getenv("HOST", "localhost")
    port = int(os.getenv("PORT", "7860"))
    if not FRONTEND.exists():
        logger.warning("frontend/dist not found: run `npm run build` in frontend/ or use the Vite dev server (npm run dev).")
    logger.info(f"Agent Studio on http://{host}:{port}")
    uvicorn.run(app, host=host, port=port)
