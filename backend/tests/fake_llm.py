"""A scripted LLM for tests: no network, deterministic."""

import copy


class FakeLLM:
    def __init__(self, json_responses=None, agent_turns=None, caller_turns=None, json_fn=None):
        self.json_responses = list(json_responses or [])
        self.json_fn = json_fn
        self.agent_turns = list(agent_turns or [])
        self.caller_turns = list(caller_turns or [])
        self.json_calls = []
        self.chat_calls = []

    async def complete_json(self, messages, model=None, temperature=0.2):
        self.json_calls.append(copy.deepcopy(messages))
        if self.json_fn:
            return self.json_fn(messages)
        return self.json_responses.pop(0)

    async def chat(self, messages, tools=None, model=None, temperature=0.7):
        self.chat_calls.append({"messages": copy.deepcopy(messages), "tools": tools})
        is_caller = messages[0]["content"].startswith("You are role-playing")
        queue = self.caller_turns if is_caller else self.agent_turns
        if not queue:
            return {"content": "[HANGUP]" if is_caller else "Goodbye.", "tool_calls": []}
        return queue.pop(0)
