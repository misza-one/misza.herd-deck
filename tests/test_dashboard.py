import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from com_misza_herd.herd.client import HerdAgent, HerdMachine, HerdSnapshot
from com_misza_herd.herd.dashboard import Dashboard
from com_misza_herd.herd.window import terminal_address


def machine(key, label, online=True):
    return HerdMachine(id=key, label=label, online=online)


def agent(key, host, status, pane='w1:p1'):
    return HerdAgent(machine_id=key, host=host, status=status, pane_id=pane,
                     kind='omp', workspace=host, workspace_number=1, tab_number=1)


def snapshot(machines, agents=(), connected=True):
    return HerdSnapshot(machines=tuple(machines), agents=tuple(agents), connected=connected)


class DashboardTest(unittest.TestCase):
    def test_priority_and_routing_not_confused_by_duplicate_host_labels_or_pane_ids(self):
        data = snapshot([machine('', 'Local'), machine('a', 'VM'), machine('b', 'VM')],
                        [agent('', 'Local', 'idle'), agent('a', 'VM', 'done'), agent('b', 'VM', 'blocked'),
                         agent('a', 'VM', 'working', 'w1:p2')])
        board = Dashboard()
        keys = board.layout(data)
        self.assertEqual([key.status for key in keys[:4]], ['blocked', 'done', 'working', 'idle'])
        self.assertEqual(board.press(keys[0]), ('b', 'w1:p1'))
        self.assertEqual(board.press(keys[11]), ('a', ''))
        page = board.layout(data)
        self.assertEqual([(k.status, board.press(k)) for k in page if k.role == 'agent'],
                         [('done', ('a', 'w1:p1')), ('working', ('a', 'w1:p2'))])
        board.press(page[10])
        self.assertEqual(board.press(board.layout(data)[10]), ('', ''))
        self.assertEqual(board.press(board.layout(data)[0]), ('', 'w1:p1'))

    def test_overflow_hosts_agents_wrap_and_shrinking_inventory(self):
        machines = [machine(str(i), f'Host {i}') for i in range(7)]
        agents = [agent('6', 'Host 6', 'done', f'w1:p{i}') for i in range(23)]
        data = snapshot(machines, agents)
        board = Dashboard()
        shown = set()
        for _ in range(3):
            keys = board.layout(data)
            shown.update(k.pane_id for k in keys if k.role == 'agent')
            board.press(keys[9])
        self.assertEqual(shown, {a.pane_id for a in agents})
        board.press(board.layout(data)[14])
        keys = board.layout(data)
        self.assertEqual(board.press(keys[12]), ('6', ''))
        first = board.layout(data)
        board.press(first[14])
        second = board.layout(data)
        self.assertNotEqual(second[0].pane_id, first[0].pane_id)
        board.press(second[13])
        self.assertEqual(board.layout(data)[0], first[0])
        board.press(board.layout(data)[14])
        shrunk = board.layout(snapshot(machines, agents[:1]))
        self.assertEqual(board.press(shrunk[0]), ('6', 'w1:p0'))
        removed = board.layout(snapshot(machines[:1]))
        self.assertEqual((removed[10].role, removed[10].machine_id), ('machine', '0'))

    def test_offline_page_and_lost_bridge_cannot_focus_a_stale_agent(self):
        board = Dashboard()
        keys = board.layout(snapshot([machine('x', 'VM', online=False)]))
        self.assertIsNone(board.press(keys[10]))
        page = board.layout(snapshot([machine('x', 'VM', online=False)]))
        self.assertEqual(page[0].title, 'Offline')
        self.assertIsNone(board.press(page[11]))
        lost = board.layout(snapshot([], connected=False))
        self.assertEqual(lost[0].role, 'connect')
        self.assertFalse(any(k.role in ('agent', 'machine', 'switch') for k in lost))

    def test_raise_only_uniquely_identifiable_terminal(self):
        with TemporaryDirectory() as tmp:
            proc = Path(tmp)
            (proc / '99').mkdir()
            (proc / '99' / 'stat').write_text('99 (client (deck)) S 23 0')
            windows = [{'pid': 23, 'address': '0x1'}, {'pid': 44, 'address': '0x2'}]
            self.assertEqual(terminal_address(99, windows, proc), '0x1')
            self.assertIsNone(terminal_address(99, windows + [{'pid': 23, 'address': '0x3'}], proc))
