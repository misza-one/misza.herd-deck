# Misza Herd Deck

[StreamController](https://github.com/StreamController/StreamController) dashboard for
the **existing local Herdr window**. A key selects the saved machine and, for an
agent, its pane. No new terminal, keyboard injection, Omaherd monitor list, or
second set of SSH connections. The stock Herdr server stays in charge of sessions.

## Use the deck

- **Dashboard:** the top two rows put agents waiting for input (`WAIT`) first,
  followed by `DONE`, `RUN`, `IDLE`, and unclassified agents. Within a group,
  ordering is deterministic. The header includes the machine; the body shows the
  project and the branch when available, otherwise the agent kind.
  `WAIT` lights the face orange and marks its machine's waiting count in orange.
  `RUN` has a bright cyan band; `IDLE` stays charcoal.
- **Machine pages:** press a machine in the bottom row to switch the existing
  Herdr client to it and filter the deck to its agents. Offline machines remain
  browsable but cannot be focused. **Dashboard** goes back on the deck without
  switching terminals. **Focus** returns the TUI to this page's machine.
- Machine shortcuts have a number and a matching color on both pages. A check
  marks the current machine. The grid returns to the dashboard; the target focuses a machine.
- **Overflow:** arrows page through agents; the stacked `Machines` key pages through hosts
  when there are more than five. All views use the same 15-key `HERD` page;
  no page files to regenerate when you rename or add a machine.
- Press an agent to focus it by **profile ID + pane ID**, not by label or global
  key position. On Hyprland the terminal is raised only when it can be identified
  unambiguously. Close a Herdr modal before switching. `Start client` on the deck
  means there is no connection to a deck-enabled client, not that there are no agents.

## Install and attach

Linux, [Herdr **0.9.5**](https://github.com/herdrdev/herdr/tree/v0.9.5), and
StreamController are required. The stock client has no public command to change
the machine shown in its window. This repo builds a separate `herdr-deck-client`
from pinned upstream source, with an owner-only Unix socket for inventory and
selection. It does **not** replace `/usr/bin/herdr`. Recheck client compatibility
before upgrading the Herdr server.

```sh
./install.sh
```

The first build needs Cargo/Rust ≥1.96.1, Zig 0.16.0, a C toolchain, `curl` and
`patch`. The installer reuses `build/herdr-deck-client` when present. To rebuild
after a client source change, run `./herdr-client/build.sh` before `./install.sh`.
It installs the private binary in `~/.local/bin`, copies only the `com_misza_herd`
plugin and adds the 5 × 3 `HERD` page **only if missing**. For a non-default
StreamController data directory, set `STREAMCONTROLLER_DATA`.

1. Restart StreamController and select the `HERD` page on your deck.
2. In your existing Herdr window, **detach the client, not the server**. Use
   your configured `detach` binding. From the outer shell in that **same
   terminal**, reattach to the running default session:
   ```sh
   herdr-deck-client client
   ```
3. Use your existing saved machines (`herdr machine list`). Keys populate from
   the attached client, including remote agents. Use only one deck-enabled local
   client at a time. To go back to stock, detach and run `herdr`.

While the page is visible, the deck reads one local inventory every two seconds.
Unchanged snapshots do not repaint keys. Key art is static: no pulse timers,
branch marquee, or per-agent SSH/Git processes.

## Verify

```sh
HERDR_DECK_TEST_CLIENT="$PWD/build/herdr-deck-client" python -m unittest discover -s tests
```

The PTY test uses disposable sessions and a local stand-in for the SSH transport.
It checks which pane is actually displayed before and after a machine switch.
