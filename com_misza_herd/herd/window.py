"""Raise the terminal containing the acknowledged client; never guess by window title."""

import json
import logging
import os
import subprocess
from pathlib import Path


def terminal_address(pid, windows, proc=Path('/proc')):
    while pid > 1:
        matches = [w['address'] for w in windows if w['pid'] == pid and w.get('mapped', True)]
        if matches:
            return matches[0] if len(matches) == 1 else None
        try:
            # comm can contain spaces and parentheses; ppid is the field after state.
            pid = int((proc / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()[1])
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            break
    return None


def raise_terminal(pid):
    if not os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'):
        return
    try:
        result = subprocess.run(['hyprctl', '-j', 'clients'], check=True, capture_output=True, timeout=2)
        address = terminal_address(pid, json.loads(result.stdout))
        if address:
            subprocess.run(['hyprctl', 'dispatch', f'hl.dsp.focus({{ window = "address:{address}" }})'],
                           check=True, capture_output=True, timeout=2)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        # The machine already switched. A missing compositor must not turn it into a failed press.
        logging.getLogger(__name__).debug('Could not raise Herdr terminal: %s', exc)
