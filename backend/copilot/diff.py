#
# Structural diff between two agent configs. The Copilot always returns a whole
# new agent; the diff is what the user reviews (and what the canvas colours).
#

AGENT_FIELDS = ("name", "persona", "initial_node", "voice_id", "model", "stt_language")
NODE_FIELDS = ("task_messages", "role_message", "pre_actions", "post_actions", "end")
EDGE_FIELDS = ("description", "target", "properties", "required")


def _edges(node: dict) -> dict:
    return {e["function"]: e for e in node.get("edges", [])}


def _norm(v):
    return v if v not in (None, [], {}, "") else None


def diff_configs(old: dict, new: dict) -> dict:
    old = old or {"nodes": []}
    out = {"agent": [], "nodes_added": [], "nodes_removed": [], "nodes_changed": {},
           "edges_added": [], "edges_removed": [], "edges_changed": []}

    for f in AGENT_FIELDS:
        if _norm(old.get(f)) != _norm(new.get(f)):
            out["agent"].append(f)

    old_nodes = {n["name"]: n for n in old.get("nodes", [])}
    new_nodes = {n["name"]: n for n in new.get("nodes", [])}

    for name in new_nodes:
        if name not in old_nodes:
            out["nodes_added"].append(name)
    for name in old_nodes:
        if name not in new_nodes:
            out["nodes_removed"].append(name)

    for name in set(old_nodes) & set(new_nodes):
        o, n = old_nodes[name], new_nodes[name]
        fields = [f for f in NODE_FIELDS if _norm(o.get(f)) != _norm(n.get(f))]
        oe, ne = _edges(o), _edges(n)
        for fn in ne:
            if fn not in oe:
                out["edges_added"].append({"node": name, "function": fn, "target": ne[fn].get("target")})
        for fn in oe:
            if fn not in ne:
                out["edges_removed"].append({"node": name, "function": fn, "target": oe[fn].get("target")})
        for fn in set(oe) & set(ne):
            ch = [f for f in EDGE_FIELDS if _norm(oe[fn].get(f)) != _norm(ne[fn].get(f))]
            if ch:
                out["edges_changed"].append({"node": name, "function": fn, "fields": ch})
        if fields:
            out["nodes_changed"][name] = fields
    for name in out["nodes_added"]:
        for fn, e in _edges(new_nodes[name]).items():
            out["edges_added"].append({"node": name, "function": fn, "target": e.get("target")})
    return out


def is_empty(d: dict) -> bool:
    return not any(d[k] for k in d)


def summarize(d: dict) -> str:
    parts = []
    if d["nodes_added"]:
        parts.append(f"+{len(d['nodes_added'])} node(s)")
    if d["nodes_removed"]:
        parts.append(f"-{len(d['nodes_removed'])} node(s)")
    if d["nodes_changed"]:
        parts.append(f"~{len(d['nodes_changed'])} node(s) edited")
    ne = len(d["edges_added"]) + len(d["edges_removed"]) + len(d["edges_changed"])
    if ne:
        parts.append(f"{ne} transition change(s)")
    if d["agent"]:
        parts.append("agent settings: " + ", ".join(d["agent"]))
    return "; ".join(parts) or "no changes"
