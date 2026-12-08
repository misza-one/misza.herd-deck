"""HERDR_DECK_TEST_CLIENT=/path/to/herdr-deck-client python tests/test_focus.py

Two disposable stock servers, a single non-desktop PTY, and Herdr's real saved-
machine bridge. Only the SSH transport is replaced, as in upstream client_mode.rs.
"""

import fcntl
import json
import os
from pathlib import Path
import pty
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from com_misza_herd.herd.client import HerdClient
from com_misza_herd.herd.dashboard import Dashboard
from com_misza_herd.herd.focus import FocusError, focus, inventory


def until(fn, timeout=7):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := fn():
            return result
        time.sleep(0.03)
    raise AssertionError(f"Timed out: {fn.__name__}")


def request(server_env, method, **params):
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(2)
        conn.connect(server_env['HERDR_SOCKET_PATH'])
        conn.sendall(json.dumps(dict(id='test', method=method, params=params)).encode() + b'\n')
        with conn.makefile('rb') as stream:
            reply = json.loads(stream.readline())
    if 'error' in reply:
        raise AssertionError(reply['error'])
    return reply['result']


class FocusTests(unittest.TestCase):
    def test_missing_client_reports_how_to_attach(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, XDG_RUNTIME_DIR=root):
            with self.assertRaisesRegex(FocusError, 'herdr-deck-client client'):
                focus('', 'w1:p1')

    @unittest.skipUnless(os.environ.get('HERDR_DECK_TEST_CLIENT'), 'requires the deck-enabled Herdr client')
    def test_same_window_saved_machine_and_local_with_colliding_ids(self):
        client_bin = Path(os.environ['HERDR_DECK_TEST_CLIENT']).resolve(strict=True)
        stock = shutil.which('herdr')
        self.assertIsNotNone(stock)
        tmp = tempfile.TemporaryDirectory(prefix='hd-')
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        fixture_bin = root / 'bin'
        fixture_bin.mkdir()
        shell = fixture_bin / 'test-shell'
        shell.write_text('#!/bin/sh\nprintf "%s\\n" "$SCREEN_MARK"\nexec /bin/sh -i\n')
        shell.chmod(0o700)
        profile = '0123456789abcdef0123456789abcdef'

        def start(cmd, **kwargs):
            child = subprocess.Popen(cmd, cwd=root, **kwargs)
            def stop():
                child.terminate()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            self.addCleanup(stop)
            return child

        def server(name):
            home = root / name
            home.mkdir(mode=0o700)
            config = home / 'herdr'
            config.mkdir()
            config_file = config / 'config.toml'
            config_file.write_text('onboarding = false\n[remote]\nmanage_ssh_config = false\n')
            env = dict(PATH=f'{fixture_bin}:/usr/bin', HOME=str(home), TERM='xterm-256color',
                       SHELL=str(shell), XDG_CONFIG_HOME=str(home), XDG_STATE_HOME=str(home),
                       XDG_RUNTIME_DIR=str(home), HERDR_CONFIG_PATH=str(config_file),
                       HERDR_SOCKET_PATH=str(home / 'h.sock'))
            start([stock, 'server'], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            until(lambda: Path(env['HERDR_SOCKET_PATH']).is_socket())
            created = request(env, 'workspace.create', cwd=str(home), label='Project', focus=True,
                              env={'SCREEN_MARK': f'{name.upper()}_PANE_VISIBLE'})
            pane = created['root_pane']['pane_id']
            request(env, 'pane.report_agent', pane_id=pane, source='fixture', agent='codex', state='working')
            return env, pane

        local, local_pane = server('local')
        remote, remote_pane = server('remote')
        self.assertEqual(local_pane, remote_pane, 'fixture must contain colliding pane IDs')
        # The target agent is not initially selected on the saved machine.
        request(remote, 'workspace.create', cwd=remote['HOME'], label='Other', focus=True,
                env={'SCREEN_MARK': 'OTHER_REMOTE_PANE'})
        ssh = fixture_bin / 'ssh'
        ssh.write_text('#!/bin/sh\n' + '\n'.join(f'export {k}={shlex.quote(v)}' for k,v in remote.items())
                       + '\nfor arg do last="$arg"; done\nexec /bin/sh -c "$last"\n')
        ssh.chmod(0o700)
        catalog = Path(local['XDG_STATE_HOME']) / 'herdr' / 'client'
        catalog.mkdir(exist_ok=True, parents=True)
        (catalog / 'endpoints.json').write_text(json.dumps({'version': 1, 'ssh': [
            dict(id=profile, label='Local', target='fixture-only', session='default', enabled=True)]}))
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 120, 0, 0))
        def attach_tty():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        try:
            client = start([client_bin, 'client'], env=local, stdin=slave, stdout=slave, stderr=slave, preexec_fn=attach_tty)
        finally:
            os.close(slave)
        screen = bytearray()
        def drain():
            try:
                while chunk := os.read(master, 65536):
                    screen.extend(chunk)
            except OSError:
                pass  # PTY closed by the child.
        threading.Thread(target=drain, daemon=True).start()
        with patch.dict(os.environ, XDG_RUNTIME_DIR=local['XDG_RUNTIME_DIR']):
            def connected():
                if client.poll() is not None:
                    self.fail(f'fixture client exited: {screen[-512:]!r}')
                try:
                    hosts = inventory()
                except FocusError:
                    return False
                return len(hosts) == 2 and all(h['online'] and h['agents'] for h in hosts)
            until(connected)
            data, board = HerdClient(), Dashboard()
            data._poll()
            dashboard = board.layout(data.snapshot)
            remote_key = next(k for k in dashboard if k.role == 'agent' and k.machine_id == profile)
            target = board.press(remote_key)
            self.assertEqual(target, (profile, remote_pane))
            assert target is not None
            self.assertEqual(focus(*target), client.pid)
            until(lambda: b'REMOTE_PANE_VISIBLE' in screen)
            self.assertEqual([m['id'] for m in inventory() if m['selected']], [profile])
            with self.assertRaisesRegex(FocusError, 'agent left'):
                focus(profile, 'w999:p999')
            with self.assertRaises(FocusError):
                focus('Local', local_pane)  # label is ambiguous, not an ID
            before = len(screen)
            local_key = next(k for k in dashboard if k.role == 'machine' and k.machine_id == '')
            target = board.press(local_key)
            self.assertEqual(target, ('', ''))
            assert target is not None
            self.assertEqual(focus(*target), client.pid)
            until(lambda: b'LOCAL_PANE_VISIBLE' in screen[before:])
            self.assertEqual(focus('', local_pane), client.pid)
            self.assertEqual([m['id'] for m in inventory() if m['selected']], [''])


if __name__ == '__main__':
    unittest.main()
