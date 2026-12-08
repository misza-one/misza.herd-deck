"""Shared, read-only inventory of Local and Herdr's enabled saved machines."""

from __future__ import annotations

import logging
import threading
import time
import weakref
from dataclasses import dataclass, replace
from pathlib import Path

from .focus import FocusError, inventory


LOG = logging.getLogger(__name__)
REFRESH_SEC = 2.0
LOUD_STATES = frozenset({"blocked", "done"})


@dataclass(frozen=True)
class HerdMachine:
    id: str
    label: str
    online: bool = False
    session: str = "default"
    selected: bool | None = None  # Only the attached TUI knows its current view.


LOCAL = HerdMachine("", "Local")


@dataclass(frozen=True)
class HerdAgent:
    workspace: str = ""
    kind: str = ""
    status: str = "unknown"
    pane_id: str = ""
    session: str = "default"
    host: str = "Local"  # Display only; never use for routing.
    machine_id: str = ""
    workspace_number: int = 0
    tab_number: int = 0
    branch: str = ""


@dataclass(frozen=True)
class HerdSnapshot:
    machines: tuple[HerdMachine, ...] = (LOCAL,)
    agents: tuple[HerdAgent, ...] = ()
    connected: bool = False


def _branch_at(cwd: str) -> str:
    """Resolve ordinary repositories and linked worktrees without forking git."""
    directory = Path(cwd)
    if not directory.is_absolute():
        return ""
    try:
        for parent in (directory, *directory.parents):
            git = parent / ".git"
            if git.is_file():
                with git.open(errors="replace") as stream:
                    prefix, _, path = stream.readline(4096).strip().partition(": ")
                if prefix != "gitdir" or not path:
                    return ""
                git = parent / path
            elif not git.is_dir():
                continue
            head = git / "HEAD"
            if not head.is_file():
                return ""
            with head.open(errors="replace") as stream:
                ref = stream.readline(4096).strip()
            if ref.startswith("ref: refs/heads/"):
                return ref[len("ref: refs/heads/"):]
            return ref[:8] if len(ref) in (40, 64) and all(c in "0123456789abcdef" for c in ref) else ""
    except (OSError, ValueError):
        pass
    return ""


def _reported_branch(row):
    tokens = row.get("tokens") or {}
    return row.get("branch") or tokens.get("git_branch") or tokens.get("branch") or ""


def _agents(machine, data, branch_for):
    if not data["agents"]:
        return []
    workspaces = {w["workspace_id"]: w for w in data["workspaces"]}
    tabs = {t["tab_id"]: t for t in data["tabs"]}
    panes = {p["pane_id"]: p for p in data["panes"]}
    agents = []
    for row in data["agents"]:
        pane_id = row["pane_id"]
        workspace = workspaces.get(row["workspace_id"], {})
        tab = tabs.get(row["tab_id"], {})
        pane = panes.get(pane_id, {})
        branch = _reported_branch(row) or _reported_branch(pane) or _reported_branch(workspace)
        if not branch and not machine.id:
            cwd = (row.get("foreground_cwd") or pane.get("foreground_cwd")
                   or row.get("cwd") or pane.get("cwd"))
            if cwd:
                branch = branch_for(cwd)
        agents.append(HerdAgent(
            machine_id=machine.id, host=machine.label, session=machine.session, pane_id=pane_id,
            workspace=workspace.get("label") or row["workspace_id"],
            workspace_number=workspace.get("number", 0), tab_number=tab.get("number", 0),
            kind=(row.get("agent") or row.get("display_agent") or row.get("name") or "").lower(),
            status=row.get("agent_status") or "unknown", branch=branch[:48],
        ))
    agents.sort(key=lambda a: (a.workspace_number, a.tab_number, a.pane_id))
    return agents


class HerdClient:
    def __init__(self):
        self.snapshot = HerdSnapshot()
        self._pending = {}
        self._branches = {}
        self._branch_prune = 0.0
        self._subscribers = weakref.WeakSet()
        self._condition = threading.Condition()
        self._closed = False
        self._refresh = False
        self._thread = None

    def subscribe(self, action):
        with self._condition:
            if self._closed:
                return
            if not self._subscribers:
                self._refresh = True
            self._subscribers.add(action)
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, name="MiszaHerdPoll", daemon=True)
                self._thread.start()
            self._condition.notify()

    def unsubscribe(self, action):
        with self._condition:
            self._subscribers.discard(action)
            self._condition.notify()

    def request_refresh(self):
        with self._condition:
            if self._subscribers and not self._closed:
                self._refresh = True
                self._condition.notify()

    def shutdown(self):
        with self._condition:
            self._closed = True
            self._subscribers.clear()
            self._condition.notify_all()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join()

    def _branch(self, cwd):
        now = time.monotonic()
        cached = self._branches.get(cwd)
        if cached and cached[0] > now:
            return cached[1]
        if now >= self._branch_prune:
            self._branch_prune = now + 30
            self._branches = {k: v for k, v in self._branches.items() if v[0] > now}
        branch = _branch_at(cwd)
        self._branches[cwd] = (now + 30, branch)
        return branch

    def _publish(self, snapshot):
        with self._condition:
            if self._closed or self.snapshot == snapshot:
                return
            self.snapshot = snapshot
            subscribers = list(self._subscribers)
        for action in subscribers:
            try:
                action.on_herd_snapshot(snapshot)
            except Exception:
                LOG.exception("Herdr snapshot subscriber failed")

    def _poll(self):
        try:
            rows = inventory()
            machines = []
            agents = []
            for row in sorted(rows, key=lambda row: bool(row["id"])):
                machine = HerdMachine(row["id"], row["label"], row["online"], row["session"], row["selected"])
                machines.append(machine)
                if machine.online:
                    agents.extend(_agents(machine, row, self._branch))
            if not machines or machines[0].id != "":
                raise ValueError("Missing Local machine")
        except (FocusError, KeyError, TypeError, AttributeError, ValueError):
            self._pending.clear()
            if self.snapshot.connected:
                # Keep the machine directory visible, never an actionable stale pane.
                self._publish(HerdSnapshot(tuple(
                    replace(m, online=False, selected=None) for m in self.snapshot.machines
                )))
            return

        # Herdr briefly reports done/idle between an agent's own steps.
        # Require two consecutive samples before changing loud color families.
        previous = {(a.machine_id, a.session, a.pane_id): a.status for a in self.snapshot.agents}
        pending = {}
        for i, agent in enumerate(agents):
            key = agent.machine_id, agent.session, agent.pane_id
            old = previous.get(key)
            if (old is not None and (old in LOUD_STATES) != (agent.status in LOUD_STATES)
                    and self._pending.get(key) != agent.status):
                pending[key] = agent.status
                agents[i] = replace(agent, status=old)
        self._pending = pending
        self._publish(HerdSnapshot(tuple(machines), tuple(agents), connected=True))

    def _loop(self):
        next_poll = 0.0
        while True:
            with self._condition:
                while not self._closed:
                    remaining = next_poll - time.monotonic()
                    if self._subscribers and (self._refresh or remaining <= 0):
                        break
                    self._condition.wait(remaining if self._subscribers else None)
                if self._closed:
                    return
                self._refresh = False
            self._poll()
            next_poll = time.monotonic() + (REFRESH_SEC if self.snapshot.connected else 5)
