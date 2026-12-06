# Handoff

Where the bridge stands, for the next session.

## Current state (0.3.8, 2026-12-05)

- Checked against the INDX Suite public beta (`suite-beta` branch of BondtechAB/INDX, commit bf0e4f4), which replaces the closed beta zips. Still API 1.3; no bridge behavior changed.
- Tests: `python3 tests/test_indx_bridge.py [path/to/indx_remap.py]`. 162 checks alone, 183 with the suite's `indx_remap.py`.
- Install check against the suite: copy its `klipper_extras/*.py` into `<dir>/klippy/extras/` and its `macros/*.cfg` into `<dir2>/indx/`, then `python3 tools/check_compat.py --klipper <dir> --config <dir2>`. All INDX lines pass; AFC and Kalico lines need a real install.
- 0.3.6 fixed the `version:` INDX reports (was stuck at 0.3.2); a test keeps it equal to `VERSION`.
- 0.3.7: review for the public release (docs, install check finds Kalico itself, LICENSE). `check_compat.py` passed in full against real Kalico d13618c + AFC DEV bc914b1 + the suite: build a folder with Kalico's `klippy/`, AFC's `extras/*.py` in `klippy/extras/` and INDX's `klipper_extras/*.py` in `klippy/plugins/`.
- 0.3.8: AFC v1.3.0 (main) replaces the DEV requirement. Watch for Kalico taking Klipper f7e0207c4 (`cartesian_stepper_alloc` with three doubles in `klippy/chelper/__init__.py`): check_compat FAILs any AFC without `_alloc_x_stepper_kinematics` then. Tests: `python3 tests/test_check_compat.py` (stand-in installs in a temp folder).
- The repository is public. Keep the version in three places in step (`VERSION`, `macros/indx_bridge.cfg` `version:`, the guide's `indx_bridge x.y.z`); the tests check it.

## Public suite: things to watch

- **Clog watch** (`indx_clog.py`): reads the load cell against the extruder's commanded speed. A synced lane pushing from behind (buffer at 0.9x/1.1x) is invisible to it. Default mode `warn`. If it warns on lane-fed tools, look at `INDX_CLOG_DUMP` around the finding before changing anything.
- **Print preflight** reads `t<n>_spool` for Spoolman grams. The bridge has `spoolman_link: off`, so INDX never sets the active spool, but the preflight still reads the ids. Possible feature: copy AFC's lane spool ids into `INDX_SET_SPOOL` so the preflight checks remaining filament. Not built; check first that INDX's "fill material from the spool" does not then overwrite AFC's lane material.
- **Tip shaping after every load** (`INDX_TIP_SHAPE after_load`, default on) retracts about 10 mm with the lane synced. The next lock feeds part back as a latch move (lane unsynced). Should sit well inside the buffer's travel; check on the printer.

## What changed for beta.15

INDX's own loads call `_INDX_FIL_LOAD`, and `LOAD_FILAMENT` is an alias. The bridge now wraps both (`OPTIONAL_WRAPS` in `indx_bridge.py`); the `in_load` guard keeps it to one ram.

## How to check a new INDX beta

1. Clone the `suite-beta` branch (or unzip a closed beta) into its own folder, never into the repo.
2. Run the tests with its `klipper_extras/indx_remap.py`, and `check_compat.py` against a copy of its `klipper_extras/` and `macros/`.
3. Read `docs/beta-changelog.md` and `docs/extension-api-changes.md` for every beta since the last one checked.
4. Grep its macros for every command the bridge wraps (`_install_commands`) and for who calls them. Beta.15 broke the load by changing the caller, not the command.
5. Check that the `indx:` events in `__init__` are still in `indx_api.py` `EVENTS`.

## Cold pull on a lane-fed tool (0.3.5)

The lane follows the pull in parts (`_follow_pull`, shared with the unload) and is not taken home (the user's choice: the plug stays in the tube). `_TC_LATCH_MOVE` is wrapped but only acts inside `_INDX_COLD_PULL_RUN`, on moves back, for a lane-fed tool on the head.

Open: INDX beta.15 writes the cold pull's moves as `F2400` / `F900` without `=`. On Klipper that is a "Malformed command". Confirm on the printer, and report it to Bondtech if it fails.

## Not tested here

Nothing here ran on the printer, AFC or Kalico. These are stand-ins only.

## Next on the printer

- With a lane loaded at its sensor and the tool empty, press Load on the INDX page (or `INDX_LOAD TOOL=0 TYPE=PLA`). Expected: `INDX Bridge: lane1 to T0's gears ...`, then `lane1 follows T0's load`, and the load completes.
- Cold pull on a lane-fed tool: `INDX_COLD_PULL TOOL=0`. Expected: the lane rams on the load, then `T0 cold pull, 10 mm in 2 parts` and `65 mm in 9 parts` with the lane following, then `lane1 followed the cold pull back 75 mm`. If INDX stops with "Malformed command" at the pull, that is INDX's `F2400` (see above).
