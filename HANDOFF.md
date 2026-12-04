# Handoff

Where the bridge stands, for the next session.

## Current state (0.3.3, 2026-12-04)

- Checked against INDX v1.0-beta.15. Branch `fix/indx-beta-15`, stacked on `indx-beta-12.1` (PR #1, 0.3.2). Merge #1 first, then the beta.15 PR.
- Tests: `python3 tests/test_indx_bridge.py [path/to/indx_remap.py]`. 150 checks alone, 171 with beta.15's `indx_remap.py`.
- Install check against a beta.15 tree: `python3 tools/check_compat.py --klipper <dir with klippy/extras> --config <dir with indx/*.cfg>`. All INDX lines pass; AFC and Kalico lines need a real install.

## What changed for beta.15

INDX's own loads call `_INDX_FIL_LOAD`, and `LOAD_FILAMENT` is an alias. The bridge now wraps both (`OPTIONAL_WRAPS` in `indx_bridge.py`); the `in_load` guard keeps it to one ram.

## How to check a new INDX beta

1. Unzip into its own folder, never into the repo.
2. Run the tests with its `klipper_extras/indx_remap.py`, and `check_compat.py` against a copy of its `klipper_extras/` and `macros/`.
3. Read `docs/beta-changelog.md` and `docs/extension-api-changes.md` for every beta since the last one checked.
4. Grep its macros for every command the bridge wraps (`_install_commands`) and for who calls them. Beta.15 broke the load by changing the caller, not the command.
5. Check that the `indx:` events in `__init__` are still in `indx_api.py` `EVENTS`.

## Not tested here

Nothing here ran on the printer, AFC or Kalico. These are stand-ins only.

## Next on the printer

- With a lane loaded at its sensor and the tool empty, press Load on the INDX page (or `INDX_LOAD TOOL=0 TYPE=PLA`). Expected: `INDX Bridge: lane1 to T0's gears ...`, then `lane1 follows T0's load`, and the load completes.
- Cold pull on a lane-fed tool (it goes through `_INDX_FIL_LOAD`, so the lane rams). Not tried yet.
