"""StreamController adapter. One subscription and one layout per visible deck page."""

from __future__ import annotations

import weakref

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib

from src.backend.PluginManager.InputBases import KeyAction

from ...dashboard import Dashboard
from ...render import render


class DeckBoard:
    def __init__(self, plugin, page):
        self.plugin = plugin
        self.page = weakref.ref(page)
        self.actions = weakref.WeakSet()
        self.view = Dashboard()
        self.active = False
        self.tiles = ()

    def activate(self):
        page = self.page()
        visible = page is not None and page.deck_controller.active_page is page and bool(self.actions)
        if self.active != visible:
            self.active = visible
            if visible:
                self.plugin.herd_client.subscribe(self)
                self.refresh()
            else:
                self.plugin.herd_client.unsubscribe(self)
                self.tiles = ()
                for action in self.actions:
                    action.tile = None

    def refresh(self):
        if self.active:
            self.tiles = self.view.layout(self.plugin.herd_client.snapshot)
            for action in self.actions:
                action.paint(self.tiles)

    def on_herd_snapshot(self, snapshot):
        # Snapshot is immutable; always take the latest when GTK drains the queue.
        GLib.idle_add(self.refresh)

    def press(self, tile, action):
        if not self.active or action.tile != tile:
            return
        if tile.role == "connect":
            self.plugin.notify("In your Herdr terminal, detach the client, then run: herdr-deck-client client")
            return
        target = self.view.press(tile)
        if tile.role != "agent":
            self.refresh()
        if target is not None:
            self.plugin.activate_target(target, action)


class HerdSlotAction(KeyAction):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.board = None
        self.tile = None
        self.index = 0
        self._update_queued = False

    def slot(self) -> int:
        try:
            return max(0, min(14, int(self.get_settings().get("slot", 0))))
        except (TypeError, ValueError):
            return 0

    def on_ready(self) -> None:
        self.set_top_label("", update=False)
        self.set_center_label("", update=False)
        self.set_bottom_label("", update=False)
        self.on_update()

    def on_update(self):
        if not self._update_queued:
            self._update_queued = True
            GLib.idle_add(self._attach_board)

    def _attach_board(self):
        self._update_queued = False
        # A host-requested redraw may follow replacement of the key's image buffer.
        self.tile = None
        if self.page is None:
            return
        self.index = self.slot()
        self.board = self.plugin_base.board_for(self.page)
        self.board.actions.add(self)
        self.board.activate()
        if self.board.tiles:
            self.paint(self.board.tiles)

    def paint(self, tiles):
        tile = tiles[self.index]
        if self.tile == tile or not self.get_is_present():
            return
        self.set_media(image=render(tile), size=1.0, update=True)
        self.tile = tile

    def on_key_down(self, *args, **kwargs):
        if self.board is not None and self.tile is not None:
            GLib.idle_add(self.board.press, self.tile, self)

    def on_removed_from_cache(self):
        GLib.idle_add(self._detach_board)
        super().on_removed_from_cache()

    def on_remove(self):
        GLib.idle_add(self._detach_board)
        super().on_remove()

    def _detach_board(self):
        if self.board is not None:
            self.board.actions.discard(self)
            self.board.activate()
            self.board = None
            self.tile = None

    def get_config_rows(self):
        row = Adw.SpinRow.new_with_range(0, 14, 1)
        row.set_title("Herd slot")
        row.set_subtitle("0–9: agents · 10–14: navigation")
        settings = self.get_settings()
        row.set_value(float(self.slot()))
        if "slot" not in settings:
            settings["slot"] = self.slot()
            self.set_settings(settings)
        row.connect("changed", self._on_slot_changed)
        return [row]

    def _on_slot_changed(self, spin):
        settings = self.get_settings()
        settings["slot"] = int(round(spin.get_value()))
        self.set_settings(settings)
        self.on_update()
