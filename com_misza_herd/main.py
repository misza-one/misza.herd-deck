"""StreamController entry point for the Misza Herd plugin."""

import logging
import threading
import weakref

import globals as gl
from gi.repository import GLib, Gio
from src.Signals import Signals
from src.backend.PluginManager.ActionHolder import ActionHolder
from src.backend.PluginManager.ActionInputSupport import ActionInputSupport
from src.backend.PluginManager.PluginBase import PluginBase
from src.backend.DeckManagement.InputIdentifier import Input

from .herd.actions.HerdSlot.HerdSlot import DeckBoard, HerdSlotAction
from .herd.client import HerdClient
from .herd.focus import FocusError, focus
from .herd.window import raise_terminal


class MiszaHerdPlugin(PluginBase):
    def __init__(self) -> None:
        super().__init__()

        self.herd_client = HerdClient()
        self.boards = weakref.WeakKeyDictionary()
        self._switching = False
        self._pending = None
        gl.signal_manager.connect_signal(Signals.ChangePage, self._page_changed)

        self.herd_slot_holder = ActionHolder(
            plugin_base=self,
            action_core=HerdSlotAction,
            action_id="com_misza_herd::HerdSlot",
            action_name="Herd Slot",
            action_support={
                Input.Key: ActionInputSupport.SUPPORTED,
                Input.Dial: ActionInputSupport.UNSUPPORTED,
                Input.Touchscreen: ActionInputSupport.UNSUPPORTED,
            },
        )
        self.add_action_holder(self.herd_slot_holder)

        self.register(
            plugin_name="Misza Herd",
            github_repo="https://github.com/misza-one/misza.herd-deck",
            plugin_version="0.2.0",
            app_version="1.5.0",
        )

    def board_for(self, page):
        board = self.boards.get(page)
        if board is None:
            board = self.boards[page] = DeckBoard(self, page)
        return board

    def _page_changed(self, controller, *_):
        for page, board in list(self.boards.items()):
            if page.deck_controller is controller:
                board.activate()

    def activate_target(self, target, action):
        # GTK owns the queue. Only the newest pending press matters.
        if self._switching:
            self._pending = target, action
            return
        self._switching = True

        def run():
            try:
                raise_terminal(focus(*target))
            except (FocusError, OSError) as exc:
                GLib.idle_add(self._finished, action, str(exc))
            else:
                GLib.idle_add(self._finished, action, None)

        threading.Thread(target=run, name="Herd focus", daemon=True).start()

    def _finished(self, action, error):
        self._switching = False
        if error:
            logging.getLogger(__name__).warning("Herdr focus: %s", error)
            if action.get_is_present():
                action.show_error(duration=2)
            self.notify(error)
        if self._pending:
            target, action = self._pending
            self._pending = None
            self.activate_target(target, action)

    @staticmethod
    def notify(message):
        notification = Gio.Notification.new("Herd Deck")
        notification.set_body(message)
        gl.app.send_notification("misza-herd-focus", notification)

    def on_remove(self) -> None:
        gl.signal_manager.connected_signals[Signals.ChangePage].remove(self._page_changed)
        self.herd_client.shutdown()
