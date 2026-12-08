"""Views of the same 5 × 3 HERD page; navigation never modifies a user's page file."""

from collections import Counter
from dataclasses import dataclass

from .client import HerdSnapshot


PRIORITY = {"blocked": 0, "done": 1, "working": 2, "idle": 3}
STATUS = {"blocked": "WAIT", "done": "DONE", "working": "RUN", "idle": "IDLE"}


@dataclass(frozen=True, slots=True)
class Tile:
    role: str = "empty"
    title: str = ""
    detail: str = ""
    header: str = ""
    kind: str = ""
    status: str = ""
    machine_id: str = ""
    pane_id: str = ""
    offline: bool = False
    selected: bool = False
    machine_number: int = 0


EMPTY = Tile()


def _chunk(items, bank, size):
    pages = max(1, (len(items) + size - 1) // size)
    bank = min(bank, pages - 1)
    start = bank * size
    return items[start:start + size], bank, pages


class Dashboard:
    def __init__(self):
        self.machine_id = None  # None: overview. Empty string: local Herdr server.
        self.agent_bank = self.host_bank = 0

    def layout(self, snapshot: HerdSnapshot):
        machines = snapshot.machines
        if not snapshot.connected:
            return [Tile("connect", "Start client", "Press for help")] + [EMPTY] * 14
        machine_number = next((i for i, m in enumerate(machines, 1) if m.id == self.machine_id), 0)
        machine = machines[machine_number - 1] if machine_number else None
        if self.machine_id is not None and machine is None:
            self.machine_id = None
            self.agent_bank = 0
        agents = sorted((a for a in snapshot.agents if machine is None or a.machine_id == machine.id),
                        key=lambda a: (PRIORITY.get(a.status, 4), a.host.casefold(), a.machine_id,
                                       a.workspace_number, a.tab_number, a.pane_id))
        tiles = [EMPTY] * 15
        self._host_pages = 1
        capacity = 9 if machine is None and len(agents) > 10 else 10
        visible, self.agent_bank, pages = _chunk(agents, self.agent_bank, capacity)
        for i, a in enumerate(visible):
            header = STATUS.get(a.status, a.status.upper())
            tiles[i] = Tile("agent", a.workspace, a.branch or a.kind, header if machine else f"{a.host} · {header}",
                            a.kind, a.status, a.machine_id, a.pane_id)
        if not agents:
            label = "Offline" if machine and not machine.online else "No agents" if machines else "Connecting"
            tiles[0] = Tile("info", label, machine.label if machine else "Dashboard")
        if pages > 1:
            tiles[9 if machine is None else 14] = Tile("next_agents", "Next", f"Agents {self.agent_bank + 1}/{pages}")
        if machine is not None:
            tiles[10] = Tile("home", "Dashboard", "All machines")
            detail = "Offline" if not machine.online else "Current" if machine.selected else "Focus"
            tiles[11] = Tile("switch", machine.label, detail, machine_id=machine.id,
                             offline=not machine.online, selected=bool(machine.selected), machine_number=machine_number)
            if pages > 1:
                tiles[13] = Tile("prev_agents", "Previous", f"Agents {self.agent_bank + 1}/{pages}")
        else:
            counts = Counter(a.machine_id for a in agents)
            waiting = Counter(a.machine_id for a in agents if a.status == "blocked")
            host_slots = 4 if len(machines) > 5 else 5
            visible_hosts, self.host_bank, host_pages = _chunk(machines, self.host_bank, host_slots)
            for i, m in enumerate(visible_hosts):
                detail = ("Offline" if not m.online else f"{waiting[m.id]} waiting" if waiting[m.id]
                          else f"{counts[m.id]} agent" + ("" if counts[m.id] == 1 else "s"))
                tiles[10 + i] = Tile("machine", m.label, detail, status="blocked" if waiting[m.id] else "",
                                     machine_id=m.id, offline=not m.online, selected=bool(m.selected),
                                     machine_number=self.host_bank * host_slots + i + 1)
            if host_pages > 1:
                tiles[14] = Tile("next_hosts", "Machines", f"More · {self.host_bank + 1}/{host_pages}")
            self._host_pages = host_pages
        self._agent_pages = pages
        return tiles

    def press(self, tile):
        """Return an exact (saved profile ID, pane ID) only for a focus request."""
        if tile.role == "agent":
            return tile.machine_id, tile.pane_id
        if tile.role in ("machine", "switch"):
            self.machine_id, self.agent_bank = tile.machine_id, 0
            if not tile.offline:
                return tile.machine_id, ""
        elif tile.role == "home":
            self.machine_id, self.agent_bank = None, 0
        elif tile.role in ("next_agents", "prev_agents"):
            step = 1 if tile.role == "next_agents" else -1
            self.agent_bank = (self.agent_bank + step) % self._agent_pages
        elif tile.role == "next_hosts":
            self.host_bank = (self.host_bank + 1) % self._host_pages
        return None
