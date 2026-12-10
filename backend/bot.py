#
# Voice pipeline — Prosper Product Engineer Challenge
#
# The runnable voice agent: WebRTC transport + ElevenLabs STT/TTS + OpenAI LLM,
# driven by a Pipecat Flows node graph. This file is generic — it loads an agent
# definition (JSON) via AgentBuilder and runs it. Swapping the agent is a data
# change (edit/replace the JSON), not a code change.
#
#   example_flow.json  ->  AgentBuilder  ->  Pipecat Flows graph  ->  FlowManager
#
# Run:  python bot.py   then open http://localhost:7860/client
#       (standalone, runs example_flow.json with Pipecat's prebuilt client)
#
# The Agent Studio (server.py) reuses `run_bot` to place test calls against
# whatever agent is open in the editor, and records each call for the Copilot.
#

import os
import time
from pathlib import Path
from typing import Awaitable, Callable, Optional

from dotenv import load_dotenv
from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.elevenlabs.stt import ElevenLabsRealtimeSTTService
from pipecat.services.elevenlabs.tts import ElevenLabsTTSService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.workers.runner import WorkerRunner
from pipecat_flows import FlowManager

from agent_builder import AgentBuilder

# Load .env next to this file, so the bot runs the same from the repo root or backend/.
load_dotenv(Path(__file__).parent / ".env", override=True)


# The agent this bot runs. Point this at any agent JSON (the Phase 2 Composer
# would generate one and drop it here).
AGENT_FLOW = Path(__file__).parent / "example_flow.json"


transport_params = {
    "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
}


# Called once when a call ends with: transcript messages + the node path taken.
CallEndHook = Callable[[dict], Awaitable[None]]


async def run_bot(
    transport: BaseTransport,
    runner_args: RunnerArguments,
    builder: AgentBuilder,
    on_call_end: Optional[CallEndHook] = None,
) -> None:
    config = builder.config
    logger.info(f"Starting '{config.name}' with {len(config.nodes)} nodes")

    stt = ElevenLabsRealtimeSTTService(
        api_key=os.environ["ELEVENLABS_API_KEY"],
        # Pinning the language avoids auto-detect mis-scripting short answers
        # (e.g. a name transcribed in another alphabet); empty keeps auto-detect.
        settings=ElevenLabsRealtimeSTTService.Settings(language=config.stt_language or None),
    )
    tts = ElevenLabsTTSService(
        api_key=os.environ["ELEVENLABS_API_KEY"],
        settings=ElevenLabsTTSService.Settings(voice=config.voice_id),
    )
    llm = OpenAILLMService(api_key=os.environ["OPENAI_API_KEY"], model=config.model)

    context = LLMContext()
    context_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            context_aggregator.user(),
            llm,
            tts,
            transport.output(),
            context_aggregator.assistant(),
        ]
    )

    # Response latency (caller stops speaking -> agent starts speaking), per turn.
    # Saved on the call so slow nodes/models show up next to the transcript.
    latencies: list[float] = []
    latency_observer = UserBotLatencyObserver()

    @latency_observer.event_handler("on_latency_measured")
    async def on_latency_measured(_observer, seconds: float):
        latencies.append(round(seconds, 2))
        try:
            await worker.rtvi.send_server_message({"type": "latency", "seconds": round(seconds, 2)})
        except Exception:
            pass

    worker = PipelineWorker(
        pipeline,
        observers=[latency_observer],
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )

    flow_manager = FlowManager(
        llm=llm,
        context_aggregator=context_aggregator,
        worker=worker,
        transport=transport,
    )

    # Track the path through the graph and stream it to the client UI (RTVI
    # server messages), so the editor can highlight the live node.
    started_at = time.time()
    path = [{"node": config.initial_node, "at": 0.0, "msg_index": 0}]
    transitions: list[dict] = []

    async def on_transition(source, edge, args):
        t = round(time.time() - started_at, 1)
        path.append({"node": edge.target, "at": t, "msg_index": len(context.get_messages())})
        transitions.append(
            {"from": source, "function": edge.function, "to": edge.target, "args": args, "at": t}
        )
        try:
            await worker.rtvi.send_server_message(
                {"type": "node_changed", "node": edge.target, "from": source,
                 "function": edge.function, "args": args}
            )
        except Exception as e:
            logger.debug(f"Could not notify client of transition: {e}")

    builder.on_transition = on_transition

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected — starting flow at initial node")
        await flow_manager.initialize(builder.build_initial_node())
        try:
            await worker.rtvi.send_server_message(
                {"type": "node_changed", "node": config.initial_node, "from": None}
            )
        except Exception:
            pass

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await worker.cancel()

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)
    try:
        await runner.run()
    finally:
        if on_call_end:
            try:
                await on_call_end(
                    {
                        "messages": _transcript(context, path),
                        "path": path,
                        "transitions": transitions,
                        "state": dict(flow_manager.state),
                        "duration_secs": round(time.time() - started_at, 1),
                        "latencies": latencies,
                    }
                )
            except Exception as e:
                logger.warning(f"Failed to record call: {e}")


def _transcript(context: LLMContext, path: list[dict]) -> list[dict]:
    """User/assistant turns of the call, without system/tool plumbing. Agent turns
    are tagged with the node they were spoken in (so reviews can point at it)."""
    out = []
    for i, m in enumerate(context.get_messages()):
        if not isinstance(m, dict):
            continue
        role, content = m.get("role"), m.get("content")
        if role not in ("user", "assistant") or not content:
            continue
        if isinstance(content, list):
            content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
        if content.strip():
            turn = {"role": "agent" if role == "assistant" else "caller", "text": content.strip()}
            if role == "assistant":
                turn["node"] = next((p["node"] for p in reversed(path) if p["msg_index"] <= i), None)
            out.append(turn)
    return out


async def bot(runner_args: RunnerArguments):
    """Entry point invoked by the Pipecat dev runner (and Pipecat Cloud)."""
    transport = await create_transport(runner_args, transport_params)
    builder = AgentBuilder.from_json(AGENT_FLOW)
    await run_bot(transport, runner_args, builder)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
