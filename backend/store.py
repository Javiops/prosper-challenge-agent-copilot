#
# Tiny JSON-file store for the Studio: agents (with version history and test
# scenarios) and calls (test calls, mocked production calls, their reviews).
#
# Files live in backend/data/ (git-ignored). On first run it is seeded from
# backend/seed/ so the demo has an agent and a batch of calls to review.
#

import json
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).parent
DATA = ROOT / "data"
SEED = ROOT / "seed"

_lock = threading.RLock()


def now() -> float:
    return round(time.time(), 3)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class Store:
    def __init__(self, root: Path = DATA, seed: Optional[Path] = SEED):
        self.root = root
        self.agents_dir = root / "agents"
        self.calls_dir = root / "calls"
        self.seed = seed
        if not root.exists() and seed and seed.exists():
            shutil.copytree(seed, root)
        self.agents_dir.mkdir(parents=True, exist_ok=True)
        self.calls_dir.mkdir(parents=True, exist_ok=True)

    # ---- low level -----------------------------------------------------------
    def _read(self, path: Path) -> Optional[dict]:
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def _write(self, path: Path, data: dict) -> None:
        with _lock:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)

    # ---- agents --------------------------------------------------------------
    def list_agents(self) -> list[dict]:
        out = []
        for p in sorted(self.agents_dir.glob("*.json")):
            a = self._read(p)
            out.append({
                "id": a["id"], "name": a["name"], "updated_at": a.get("updated_at"),
                "version": a["versions"][-1]["version"] if a["versions"] else 0,
            })
        return sorted(out, key=lambda a: -(a["updated_at"] or 0))

    def get_agent(self, agent_id: str) -> Optional[dict]:
        agent = self._read(self.agents_dir / f"{agent_id}.json")
        if agent is not None and "requirements" not in agent and self.seed:
            # data from before the requirement catalog: take the seed's reviewed catalog for a seeded agent
            seeded = self._read(self.seed / "agents" / f"{agent_id}.json")
            agent["requirements"] = (seeded or {}).get("requirements", [])
        return agent

    def save_agent(self, agent: dict) -> dict:
        agent["updated_at"] = now()
        self._write(self.agents_dir / f"{agent['id']}.json", agent)
        return agent

    def create_agent(self, name: str, config: dict, guidelines: str = "") -> dict:
        agent = {
            "id": new_id("agt"),
            "name": name,
            "guidelines": guidelines,
            "created_at": now(),
            "positions": {},
            "scenarios": [],
            "versions": [],
        }
        self.add_version(agent, config, "Created agent", source="manual")
        return agent

    def add_version(self, agent: dict, config: dict, message: str, source: str = "manual") -> dict:
        nxt = (agent["versions"][-1]["version"] + 1) if agent["versions"] else 1
        agent["versions"].append({
            "version": nxt, "created_at": now(), "message": message,
            "source": source, "config": config,
        })
        agent["name"] = config.get("name") or agent["name"]
        return self.save_agent(agent)

    def delete_agent(self, agent_id: str) -> None:
        p = self.agents_dir / f"{agent_id}.json"
        if p.exists():
            p.unlink()

    # ---- calls ---------------------------------------------------------------
    def list_calls(self, agent_id: Optional[str] = None) -> list[dict]:
        calls = [self._read(p) for p in self.calls_dir.glob("*.json")]
        if agent_id:
            calls = [c for c in calls if c.get("agent_id") == agent_id]
        return sorted(calls, key=lambda c: -(c.get("created_at") or 0))

    def get_call(self, call_id: str) -> Optional[dict]:
        return self._read(self.calls_dir / f"{call_id}.json")

    def save_call(self, call: dict) -> dict:
        call.setdefault("id", new_id("call"))
        call.setdefault("created_at", now())
        self._write(self.calls_dir / f"{call['id']}.json", call)
        return call
