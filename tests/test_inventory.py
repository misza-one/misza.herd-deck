import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from com_misza_herd.herd import client as herd


def data(status="working", branch="feat/inventory"):
    return {
        "workspaces": [{"workspace_id": "w1", "number": 2, "label": "project"}],
        "tabs": [{"workspace_id": "w1", "tab_id": "w1:t1", "number": 3}],
        "panes": [{"pane_id": "w1:p1", "foreground_cwd": "/remote/repo"}],
        "agents": [{"workspace_id": "w1", "tab_id": "w1:t1", "pane_id": "w1:p1",
                    "agent": "Codex", "agent_status": status, "tokens": {"branch": branch}}],
    }


def bridge_row(machine_id, label, status):
    return dict(data(status), id=machine_id, label=label, session="work", online=True, selected=False)


class InventoryTests(unittest.TestCase):
    def test_scoped_panes_and_stable_notifications_on_bridge(self):
        rows = [bridge_row("aaa", "Local", "working"), bridge_row("", "Local", "working")]
        client = herd.HerdClient()
        observer = Mock()
        client._subscribers.add(observer)
        with patch.object(herd, "inventory", return_value=rows):
            client._poll()
            self.assertEqual([(a.machine_id, a.pane_id, a.host, a.session, a.workspace, a.kind,
                               a.status, a.branch, a.workspace_number, a.tab_number)
                              for a in client.snapshot.agents], [
                (key, "w1:p1", "Local", "work", "project", "codex", "working", "feat/inventory", 2, 3)
                for key in ("", "aaa")])
            rows[0]["agents"][0]["agent_status"] = "blocked"
            client._poll()
            self.assertEqual(observer.on_herd_snapshot.call_count, 1)
            client._poll()
            self.assertEqual([a.status for a in client.snapshot.agents], ["working", "blocked"])
            client._poll()
            self.assertEqual(observer.on_herd_snapshot.call_count, 2)
            rows[0]["online"] = False  # The TUI may retain stale projected panes.
            client._poll()
            self.assertEqual([(m.id, m.online) for m in client.snapshot.machines], [("", True), ("aaa", False)])
            self.assertEqual([a.machine_id for a in client.snapshot.agents], [""])

    def test_disconnect_invalidates_targets_until_authoritative_reconnect(self):
        rows = [bridge_row("", "Local", "working"), bridge_row("id", "same", "blocked")]
        only_local = [bridge_row("", "Local", "idle")]
        client = herd.HerdClient()
        with patch.object(herd, "inventory", side_effect=[
            rows, herd.FocusError("disconnected"), [{"id": ""}], only_local,
        ]):
            client._poll()
            self.assertTrue(client.snapshot.connected)
            client._poll()
            self.assertFalse(client.snapshot.connected)
            self.assertFalse(client.snapshot.agents)
            self.assertEqual([(m.id, m.online, m.selected) for m in client.snapshot.machines],
                             [("", False, None), ("id", False, None)])
            client._poll()  # A malformed response must not re-enable stale targets.
            self.assertFalse(client.snapshot.connected)
            client._poll()
            self.assertTrue(client.snapshot.connected)
            self.assertEqual([m.id for m in client.snapshot.machines], [""])
            self.assertEqual([(a.machine_id, a.status) for a in client.snapshot.agents], [("", "idle")])

    def test_remote_branch_never_reads_same_path_on_local_filesystem(self):
        rows = [bridge_row("", "Local", "working"), bridge_row("id", "Local", "blocked")]
        rows[1]["agents"][0]["tokens"].clear()
        client = herd.HerdClient()
        with (patch.object(herd, "inventory", return_value=rows),
              patch.object(herd, "_branch_at", side_effect=AssertionError("remote cwd read locally"))):
            client._poll()
        self.assertEqual([(a.machine_id, a.branch) for a in client.snapshot.agents],
                         [("", "feat/inventory"), ("id", "")])

    def test_local_branch_in_linked_worktree_subdirectory(self):
        with tempfile.TemporaryDirectory() as root:
            checkout = Path(root) / "checkout"
            nested = checkout / "subdir"
            nested.mkdir(parents=True)
            metadata = Path(root) / "git" / "worktrees" / "side"
            metadata.mkdir(parents=True)
            (checkout / ".git").write_text("gitdir: ../git/worktrees/side\n")
            head = metadata / "HEAD"
            head.write_text("ref: refs/heads/team/feature\n")
            self.assertEqual(herd._branch_at(str(nested)), "team/feature")
            head.write_text("a1234567" * 5 + "\n")
            self.assertEqual(herd._branch_at(str(nested)), "a1234567")

    def test_refresh_during_read_coalesces_and_stale_state_is_not_delivered(self):
        client = herd.HerdClient()
        started, release, notified = (threading.Event() for _ in range(3))
        row = bridge_row("", "Local", "idle")
        timestamps = []

        def inventory():
            timestamps.append(threading.get_ident())
            started.set()
            if not release.wait(2):
                raise AssertionError("blocked inventory not released")
            return [row]

        removed = Mock()
        remaining = Mock()
        remaining.on_herd_snapshot.side_effect = lambda _: notified.set()
        with patch.object(herd, "inventory", side_effect=inventory):
            try:
                client.subscribe(removed)
                self.assertTrue(started.wait(2))
                client.unsubscribe(removed)
                client.subscribe(remaining)
                for _ in range(10):
                    client.request_refresh()
                release.set()
                self.assertTrue(notified.wait(2))
            finally:
                release.set()
                client.shutdown()
        removed.on_herd_snapshot.assert_not_called()
        remaining.on_herd_snapshot.assert_called_once()
        self.assertEqual(len(set(timestamps)), 1)
        self.assertFalse(client._thread.is_alive())


if __name__ == "__main__":
    unittest.main()
