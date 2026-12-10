#
# Static checks on an agent graph ("lint"). Errors make the agent unrunnable;
# warnings flag graph smells the editor and the Copilot should fix.
#

from dataclasses import asdict, dataclass
from typing import Optional

from .schema import AgentConfig


@dataclass
class Issue:
    level: str                 # "error" | "warning"
    message: str
    node: Optional[str] = None
    edge: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


def lint(config: AgentConfig) -> list[Issue]:
    issues: list[Issue] = []
    names = [n.name for n in config.nodes]
    name_set = set(names)

    if not config.nodes:
        return [Issue("error", "Agent has no nodes.")]

    for dup in {n for n in names if names.count(n) > 1}:
        issues.append(Issue("error", f"Node name '{dup}' is used more than once.", node=dup))

    if config.initial_node not in name_set:
        issues.append(Issue("error", f"initial_node '{config.initial_node}' is not a defined node."))

    for node in config.nodes:
        if not node.name or not node.name.replace("_", "").isalnum():
            issues.append(Issue("error", f"Node name '{node.name}' must be letters, digits or underscores.", node=node.name))
        fn_names = [e.function for e in node.edges]
        for e in node.edges:
            if e.target not in name_set:
                issues.append(Issue("error", f"Edge '{e.function}' in node '{node.name}' targets unknown node '{e.target}'.", node=node.name, edge=e.function))
            if not e.function or not e.function.replace("_", "").isalnum():
                issues.append(Issue("error", f"Function name '{e.function}' in node '{node.name}' must be letters, digits or underscores.", node=node.name, edge=e.function))
            if fn_names.count(e.function) > 1:
                issues.append(Issue("error", f"Function '{e.function}' appears twice in node '{node.name}'.", node=node.name, edge=e.function))
            for r in e.required:
                if r not in e.properties:
                    issues.append(Issue("error", f"Edge '{e.function}' requires '{r}' but does not define it.", node=node.name, edge=e.function))
            if not e.description.strip():
                issues.append(Issue("warning", f"Edge '{e.function}' has no description; the LLM won't know when to take it.", node=node.name, edge=e.function))
        if not node.end and not node.edges:
            issues.append(Issue("warning", f"Node '{node.name}' has no transitions and is not an end node: the call gets stuck there.", node=node.name))
        if node.end and node.edges:
            issues.append(Issue("warning", f"End node '{node.name}' has transitions that will never run.", node=node.name))
        if not any((m.get("content") or "").strip() for m in node.task_messages):
            issues.append(Issue("warning", f"Node '{node.name}' has no task instructions.", node=node.name))

    # Reachability from the initial node.
    if config.initial_node in name_set:
        by_name = {n.name: n for n in config.nodes}
        seen, stack = set(), [config.initial_node]
        while stack:
            cur = stack.pop()
            if cur in seen or cur not in by_name:
                continue
            seen.add(cur)
            stack.extend(e.target for e in by_name[cur].edges)
        for n in config.nodes:
            if n.name not in seen:
                issues.append(Issue("warning", f"Node '{n.name}' can't be reached from '{config.initial_node}'.", node=n.name))
        if not any(by_name[n].end for n in seen if n in by_name):
            issues.append(Issue("warning", "No end node is reachable: calls can never finish cleanly."))

    return issues
