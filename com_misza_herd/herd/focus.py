"""The deck talks to one opt-in local Herdr TUI, never to the keyboard."""

import json
import os
import socket
import struct
import threading


class FocusError(RuntimeError):
    """The client could not confirm the requested operation."""


_FOCUS_LOCK = threading.Lock()
_MAX_RESPONSE = 4 * 1024 * 1024


def _request(request, *, timeout):
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.geteuid()}"
    path = os.path.join(runtime, "herdr-deck.sock")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout)
            conn.connect(path)
            cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            pid, uid, _ = struct.unpack("3i", cred)
            if uid != os.geteuid():
                raise FocusError("The Herdr deck socket belongs to a different user.")
            message = json.dumps(request, separators=(",", ":")).encode()
            if len(message) > 512:
                raise FocusError("The requested Herdr target is too long.")
            conn.sendall(message)
            conn.shutdown(socket.SHUT_WR)
            with conn.makefile("rb") as stream:
                data = stream.readline(_MAX_RESPONSE + 1)
    except (FileNotFoundError, ConnectionRefusedError) as err:
        raise FocusError("In the Herdr terminal, detach the stock client and run `herdr-deck-client client`.") from err
    except TimeoutError as err:
        raise FocusError("Herdr did not confirm the selection in time. Check its connection in the sidebar.") from err
    except OSError as err:
        raise FocusError(f"Cannot reach the local Herdr deck client: {err}") from err
    if not data or len(data) > _MAX_RESPONSE:
        raise FocusError("Invalid response from the local Herdr deck client.")
    try:
        reply = json.loads(data)
    except (ValueError, UnicodeError) as err:
        raise FocusError("Invalid response from the local Herdr deck client.") from err
    if not isinstance(reply, dict) or "result" not in reply:
        message = reply.get("error") if isinstance(reply, dict) else None
        raise FocusError(str(message or "The local Herdr deck client rejected the request."))
    return pid, reply["result"]


def focus(machine_id: str, pane_id: str = "") -> int:
    """Return the client PID after it displays the requested machine and optional agent."""
    with _FOCUS_LOCK:
        pid, result = _request({"op": "focus", "machine": machine_id, "pane": pane_id}, timeout=9)
        if result is not True:
            raise FocusError("Herdr did not confirm a visible selection.")
        return pid


def inventory() -> list:
    """Read the attached client's machine projections in a single local round trip."""
    # The native listener serializes activation through its visible-frame ACK;
    # a read queued behind that handoff must not time out and discard valid cards.
    with _FOCUS_LOCK:
        _, result = _request({"op": "inventory"}, timeout=1.5)
    if not isinstance(result, list):
        raise FocusError("Unexpected inventory from the local Herdr deck client.")
    return result
