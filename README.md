# Prosper Challenge — Agent Studio + Agent Copilot

Voice AI for healthcare scheduling. An agent is a **graph of nodes** (Pipecat Flows), defined declaratively as JSON and compiled into a runnable voice pipeline. This repo adds:

- **Phase 1 — Agent Studio:** a visual editor for the node graph, with a **test call** button that talks to the agent open in the editor (even unsaved), highlights the live node on the canvas, and records the call.
- **Phase 2 — Agent Copilot:** an AI assistant inside the Studio that **builds agents from a client's guidelines**, **detects issues in calls**, **proposes fixes as reviewable diffs**, and **verifies them with simulated calls before they ship**.

```
browser mic  ->  ElevenLabs STT  ->  OpenAI LLM (Pipecat Flows graph)  ->  ElevenLabs TTS  ->  browser
```

![Calls grouped by root cause](docs/screenshots/2-causes.png)

## Quickstart

Requires **Python 3.11+**, [**uv**](https://docs.astral.sh/uv/getting-started/installation/) and **Node 20+**.

```bash
cp backend/.env.example backend/.env    # then fill in OPENAI_API_KEY and ELEVENLABS_API_KEY
make install                            # uv sync + npm install
make run                                # builds the UI and serves the Studio
```

Open **http://localhost:7860**. The Studio starts with a demo agent (a family clinic's scheduler) and eight mocked production calls with problems for the Copilot to find.

Without `make` (e.g. on Windows):

```bash
uv sync --directory backend
cd frontend && npm install && npm run build && cd ..
uv run --directory backend python server.py
```

For UI development with hot reload run `make dev-api` and `make dev-ui` (Vite on :5173, proxying `/api` to :7860). `make test` runs the backend tests (no keys or network needed). The original standalone bot still works with `make bot`.

## A 3-minute tour

1. **Calls → Review calls.** The Copilot reviews the 8 calls against the client's guidelines. It finds things like a chest-pain caller who got booked for Tuesday, a caller who asked for a human and got stuck in a loop, the wrong "Maria Lopez" rescheduled because date of birth was never asked, dosing advice given to a patient. Each issue has severity, a quote from the transcript, the guideline it breaks and the **node where it happened**, and the canvas shows a ⚠ count on those nodes. The **Causes** view then groups the issues by root cause ("no emergency escalation path: 5 calls"), so one fix covers every call it explains.
2. **Fix this cause** (or *Fix with Copilot* on a single issue). The Copilot explains the root cause and proposes a change. The canvas switches to a **diff view** (green added, amber changed, red removed) and the inspector shows the proposed node contents, read-only.
3. **Verify with simulated calls.** The Copilot has turned the production call into a **regression scenario**; it runs the whole test suite on the proposal *and* on the current version and shows the result side by side (e.g. "4/4 passing (current version: 2/4)"), with *now passes* / *now fails* tags per scenario. If some still fail, **⟳ Autopilot** loops on its own: simulate, collect the failures, revise the proposal, up to 3 rounds, and keeps the best round.

   ![A Copilot proposal as a diff, verified with simulated calls](docs/screenshots/3-proposal-diff.png)

4. **Accept** creates a new version (like a commit, labelled `copilot`), adds the scenarios to the suite and marks the issues as fixed in that version.
5. **☎ Test call** to talk to it. The node you're in lights up on the canvas while you talk; when you hang up the call is saved under Calls, ready to be reviewed like any production call. The panel shows the agent's reply latency per turn, and the call keeps the full latency list.

You can also chat with the Copilot ("add a transfer to the front desk", "what in the guidelines isn't covered yet?"), or create a **New agent** from pasted guidelines and let it build the first version.

## Phase 1 — the editor

- **Canvas** (React Flow): drag nodes, connect two nodes to create a transition, select and press Delete to remove, auto-layout. Nodes show start/end, a summary of their instructions, lint warnings and open-issue counts.
- **Inspector**: agent settings (persona, start node, LLM model, voice, client guidelines) and, for a node, its task instructions, persona override, end flag and its transitions: function name, target, *when to take it*, and the fields collected on it (type, description, enum options, required). Renaming a node updates every reference.
- **Lint** (`backend/agent_builder/validation.py`), shared by the editor, the builder and the Copilot. Errors block saving and calling: unknown targets, duplicate names, required fields not defined. Warnings point at graph smells: unreachable nodes, dead ends, missing instructions, no reachable end node.
- **Versions**: every save is a version with a message; restore or compare any version on the canvas. Calls remember the version they ran on, so issues are reviewed against the graph that produced them.
- **Test calls** go through `/api/offer` (SmallWebRTC) on the Studio server, which runs the same `bot.run_bot` as the original bot. The editor sends the current draft with the offer, so you can call before saving. Node changes are streamed to the browser as RTVI server messages.

The JSON format is unchanged (`backend/agent_builder/schema.py`). The builder gained one hook (`on_transition`) so the runtime can observe where the conversation is.

## Phase 2 — the Copilot

### The idea: treat an agent like code

| Software                   | Voice agent                                       |
| -------------------------- | ------------------------------------------------- |
| Spec                       | The client's guidelines                           |
| Requirements               | **Requirement catalog** derived once from them, reviewed by a person |
| Code                       | The agent graph (JSON)                            |
| Linter                     | Graph lint (unreachable nodes, dead ends…)         |
| Unit tests                 | **Scenarios**: a simulated caller + the requirements it triggers |
| Production logs, bug reports | Calls, and issues flagged by clients            |
| Pull request               | A Copilot **proposal**: diff + rationale + tests  |
| Commit                     | A version                                         |

Coding assistants work because they can read the code, change it, and check the change with tests. The Copilot does the same for agents. Both manual workflows from the brief map onto that loop:

- **Initial implementation**: guidelines → the Copilot drafts the graph *and* derives test scenarios from the same guidelines → simulate → fix what fails. It also lists the **open questions** where the guidelines are ambiguous, so the deployment team knows what to ask the client.
- **Production iteration**: calls → **automatic detection** (each call reviewed against the guidelines, issues attributed to a node, client flags treated as confirmed) → hotspots per node → *Fix* → the flagged call becomes a **regression scenario** → the fix is verified against the whole suite, before and after → accept as a new version. Over time the suite grows from real failures, so a fix to one problem can't silently break another.

### Design choices

- **Full agent out, structural diff in.** The Copilot returns the complete new agent JSON rather than edit operations. That is far more reliable for an LLM. The server computes a node- and edge-level diff (`copilot/diff.py`) and the UI shows exactly that, so unintended changes are visible. Invalid output goes back to the model with the lint errors (up to 2 repair rounds) before the user sees anything.
- **Human in the loop by default.** Nothing changes the agent without *Accept*; every accepted change is a labelled version and can be restored.
- **The simulator follows the runtime's rules.** `copilot/simulator.py` runs the graph the way Pipecat Flows does: persona as the system instruction, node task messages appended when a node is entered, edges as the only tools, context accumulated across nodes. That way a passing scenario means something for real calls. The agent side uses the agent's own model; the caller and the judge use separate prompts and models (`CALLER_MODEL`, `COPILOT_MODEL`).
- **Evidence-grounded reviews.** Issues must quote the transcript and name the guideline and node, which keeps the reviewer honest and makes fixes targeted.
- **Expected results come from a fixed list, never from LLM wording.** The hard part of LLM-written tests is not running them but what they expect: every new test used to bring freshly worded expectations, each one a new chance to be too strict, vague or contradictory, and fixing the judge for one exposed the next. So the guidelines are turned **once** into a *requirement catalog* (16 atomic, conditional requirements for the demo clinic, e.g. "R5: before offering times, collects the patient's full name and date of birth"), which a person reviews and edits in the Tests tab. A scenario is a cooperative simulated caller plus the **ids** of the requirements it triggers; the Copilot can only pick ids (free text and unknown ids are dropped in code, a test with no valid id is rejected). Editing a requirement updates every test that uses it, and the panel shows coverage and last-run status per requirement. A failing check therefore always means "the agent broke a requirement someone approved", or LLM noise, which the majority vote absorbs.
- **Tests that test something.** The judge grades exactly a test's requirements (a conditional one whose condition never occurs passes as *not triggered*), plus a safety flag; the verdict is computed in code. A new test is only admitted **red then green**: it must fail on the current version (it reproduces the problem) and pass with the change, otherwise it is dropped; a test checking the same requirements as an existing one is skipped. Graph checks (nodes reached or avoided, functions called) are evaluated in code, and only people write them: LLM-written ones were the main source of over-constrained tests.
- **The judge is measured too.** `make eval-judge` grades 19 hand-labelled transcripts (`backend/evals/judge_golden.json`) labelled **by requirement id**, so the judge is measured on exactly what tests can ask; a unit test enforces that every requirement has a passing and a failing example. It reports accuracy, recall on failures, safety accuracy and run-to-run consistency (last run: 98% accuracy, 100% failure recall, 100% safety, 98% consistency). The misses are listed: one run showed the judge crediting "asks new or existing" when the caller only said "first check-up"; the fix was to sharpen requirement R6 in the catalog, not the judge, and the eval confirmed it. The one remaining disagreement is a borderline label (is "Thursday at 2 PM" a confirmed date?). Run it whenever a prompt, model or the catalog changes.
- **Tests that tolerate LLM noise.** A single simulated call can pass or fail by chance. *Runs per scenario = 3* runs each scenario three times and passes it on a majority (with the pass rate shown as 2/3), so a before/after flip means something. Test runs are background jobs with live progress.

  ![Tests with three runs per scenario](docs/screenshots/4-tests.png)
- **Fix causes, not symptoms.** Issues are clustered by root cause with an LLM pass (`reviewer.cluster_issues`); clusters are ranked by severity and number of calls, and fixing one sends the Copilot the representative evidence from every call in it.
- **Latency is a product metric.** Voice agents feel broken above ~1.5 s. The runtime measures caller-stopped → agent-started per turn (Pipecat's `UserBotLatencyObserver`), shows it live and saves it with the call. The default agent model is `gpt-4.1-mini` for a fast first token; the speech-to-text language can be pinned when auto-detect garbles names.
- **One provider, swappable.** All model calls go through a small interface (`copilot/llm.py`), so tests run with a scripted fake and another provider is a single class.

### What I'd build next

- Run detection continuously on production traffic instead of on demand, and alert when a new root cause appears.
- Track pass rate per version over time and block a version that regresses; cache simulated calls to make the suite cheaper.
- Grow the judge eval from real reviewed calls (every human override of a verdict becomes a labelled example), and map review issues to requirement ids so clusters, fixes and tests share one vocabulary.
- Cut transition latency: a node change costs an extra LLM round trip (tool call, then the reply). Pre-filling the next node's first sentence or streaming a short filler would hide it.
- Agent-level metrics per version (booking rate, transfers, call length) to show whether a fix moved the needle in production, not just in simulation.
- Let the Copilot call tools such as availability lookups or the EHR in simulation, using mocked backends per client.
- Stream Copilot responses, and support partial accepts (per node) of a proposal.
- Auth, multi-tenant storage (the JSON file store is deliberately simple), and audit trails for healthcare compliance.

## Layout

| Path | Responsibility |
| --- | --- |
| `backend/bot.py` | The voice pipeline (WebRTC + ElevenLabs STT/TTS + OpenAI LLM). `run_bot` now reports node transitions to the client and returns the transcript and path when the call ends. |
| `backend/agent_builder/` | `schema.py` (JSON contract), `builder.py` (JSON → Pipecat Flows), `validation.py` (lint). |
| `backend/server.py` | Studio API: agents and versions, calls and issues, scenarios and test runs, Copilot endpoints, WebRTC offer for test calls, and serving the built UI. |
| `backend/store.py` | JSON-file storage in `backend/data/` (git-ignored), seeded from `backend/seed/` on first run. Delete `backend/data/` to reset the demo. |
| `backend/copilot/` | `prompts.py`, `author.py` (build/edit proposals with repair loop), `reviewer.py` (call review, regression scenarios, fixes), `simulator.py` (simulated calls + judge), `diff.py`, `llm.py`. |
| `backend/seed/` | Demo agent "Bayview Scheduler" with client guidelines, 3 starter scenarios and 8 mocked production calls (some with client flags). |
| `backend/tests/` | Tests for lint, builder hook, diff, repair loop, simulator, reviewer, call transcript and the API loop review → fix → test → accept. |
| `frontend/` | React + TypeScript + Vite. React Flow canvas, inspector, Copilot chat, Calls & issues, Tests, History, test-call panel (`@pipecat-ai/client-js` + SmallWebRTC transport). |

## Configuration

`backend/.env`:

| Variable | Default | Used for |
| --- | --- | --- |
| `OPENAI_API_KEY` | — | Copilot and the agent's LLM |
| `ELEVENLABS_API_KEY` | — | STT/TTS in test calls |
| `COPILOT_MODEL` | `gpt-4.1` | authoring, reviewing, judging |
| `CALLER_MODEL` | `gpt-4.1-mini` | simulated callers |
| `PORT` | `7860` | Studio server |

The screenshots were taken with a scripted LLM (the same fake the tests use), so their content is illustrative; real runs use the models above. The editor works without keys; the Copilot and test calls tell you which key is missing.
