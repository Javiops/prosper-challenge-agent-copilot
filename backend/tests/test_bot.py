from pipecat.processors.aggregators.llm_context import LLMContext

from bot import _transcript


def test_transcript_tags_agent_turns_with_nodes():
    ctx = LLMContext([
        {"role": "system", "content": "persona"},
        {"role": "assistant", "content": "Hi, book or cancel?"},
        {"role": "user", "content": "Book"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "1", "type": "function", "function": {"name": "choose_intent", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "1", "content": "{}"},
        {"role": "assistant", "content": "Your name?"},
    ])
    path = [{"node": "greeting", "msg_index": 0}, {"node": "collect_details", "msg_index": 4}]
    t = _transcript(ctx, path)
    assert t == [
        {"role": "agent", "text": "Hi, book or cancel?", "node": "greeting"},
        {"role": "caller", "text": "Book"},
        {"role": "agent", "text": "Your name?", "node": "collect_details"},
    ]
