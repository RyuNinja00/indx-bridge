# Handoff

Where the bridge stands, for the next session.

## Current state (0.3.14, 2026-12-23)

- 0.3.14: the user has no Spoolman. `_lane_spool` gives 0 for every lane while `afc.spoolman` is None, and `_sync_spools` waits for `afc.prep_done`. Unknown grams must never stop a print.
- 0.3.13: checked against INDX `suite-beta` 451bd89, AFC main 790e74d (v1.3.0), AFC DEV 3d329be (1.3.5), Kalico d13618c.
- `tests/test_real_afc.py <AFC folder>` (50 checks) runs the bridge against AFC's own modules. `tests/real_afc.py` is the pretend printer under them: a small config loader, Klipper's modules as far as AFC uses them, filament with a path and a buffer, late switch reports (`world.lag`), a slipping lane (`slip_back`), a failing homing move (`world.failing`), Spoolman spools (`Moonraker.spools`). When a new AFC needs something Klipper has and the stand-in lacks, it fails with an AttributeError in AFC's code: add it there. **When AFC changes, run this first**, then bring `tests/fakes.py` in line with anything it shows.
- `tests/fakes.py` holds what used to be the first half of `test_indx_bridge.py`.
- `lost` (saved as `indx_bridge_lost`): docks whose lane did not get home. Set before every move home, cleared when the load sensor proves it. A load or calibration goes home first (`_find_home`).
- Spool ids: `_sync_spools`, from `INDX_BRIDGE_SYNC`, a load, and the wraps of `INDX_REMAP_PLAN` and `INDX_PREFLIGHT` (`INDX_REMAP_PLAN` fetches the spools and caches them for the check, so `before_prime` is too late). `indx_bridge_spools` is what the bridge wrote, so an id typed in INDX is not cleared.

**Known bugs, not fixed yet** (found 2026-12-23, a prototype for the first four exists in the Claude project's `claude/deep-dive-2026-12-23.md`):

1. A load after `INDX_COLD_PULL` pushes the whole `dist_hub` although the filament is still in the tube. Mark the dock `lost` in `_cmd_latch_move`.
2. The same after Klipper stopped in the middle of a push or a pull. Mark it `lost` before the push in `_pickup_and_ram` and `_calibrate`, and before the pull in `_cmd_unload_pull`; clear it once at the gears.
3. INDX can refuse a load after the lane has pushed (the nozzle camera noted on the bed, since 451bd89; a TYPE with no preset and no TEMP). Ask first.
4. `_ev_before_prime` maps `DOCKS` through the tool map, but INDX sends docks already mapped.
5. `load_type` also replaces a material INDX has no preset for, not only a missing one.

## Before (0.3.12, 2026-12-10)

- Checked against the INDX Suite public beta (`suite-beta` branch of BondtechAB/INDX, commit 1aea913, the sixth open beta update; rechecked 2026-12-15 against 5568f4f (pickup position check removed, seat check one floor `seat_floor_g`) and 2026-12-19 against 8e44f34 (extension API 1.4), with no bridge change), which replaces the closed beta zips. API 1.4 (`api_minor` 4): `INDX_CHANGE_TOOL` / `INDX_PARK_TOOL` refuse inside another tool change or from a hook inside a tool change, G28 or the `stop` event (the bridge picks up only from its own load commands, outside any change, and its hooks never move the head; keep it that way); an extension may not declare one of INDX's own settings (the bridge's are all on `_INDX_BRIDGE`); `before_prime`'s `DOCKS` is always text (the bridge reads it with `str()`).
- Tests: `python3 tests/test_indx_bridge.py [path/to/indx_remap.py]` runs everything twice: against older AFC's methods (178 checks, 199 with the suite's `indx_remap.py`) and again by itself with `INDX_BRIDGE_TEST_AFC=1.3`, AFC v1.3.0's signatures (186, 207). Total 364 / 406 (0.3.12). `python3 tests/test_check_compat.py` for the install check.
- Install check against the suite: copy its `klipper_extras/*.py` into `<dir>/klippy/extras/` and its `macros/*.cfg` into `<dir2>/indx/`, then `python3 tools/check_compat.py --klipper <dir> --config <dir2>`. All INDX lines pass; AFC and Kalico lines need a real install.
- 0.3.6 fixed the `version:` INDX reports (was stuck at 0.3.2); a test keeps it equal to `VERSION`.
- 0.3.7: review for the public release (docs, install check finds Kalico itself, LICENSE). `check_compat.py` passed in full against real Kalico d13618c + AFC DEV bc914b1 + the suite: build a folder with Kalico's `klippy/`, AFC's `extras/*.py` in `klippy/extras/` and INDX's `klipper_extras/*.py` in `klippy/plugins/`.
- 0.3.8: AFC v1.3.0 (main) replaces the DEV requirement. Watch for Kalico taking Klipper f7e0207c4 (`cartesian_stepper_alloc` with three doubles in `klippy/chelper/__init__.py`): check_compat FAILs any AFC without `_alloc_x_stepper_kinematics` then. Tests: `python3 tests/test_check_compat.py` (stand-in installs in a temp folder).
- 0.3.9: AFC v1.3.0 (PR #912, DEV from bc914b1) requires a command context (gcmd) on move_to, move_advanced, sync/unsync_to_extruder, load_then_home, lane_tool_unloaded, AFC_error, handle_activate_extruder (also eventtime), and passes one to the methods the bridge replaces (CHANGE_TOOL, TOOL_LOAD, TOOL_UNLOAD, LANE_UNLOAD, the lane runout handlers). Every AFC call goes through `_afc()`, which passes `self.ctx`'s context only where AFC requires it (no default). The context: a bridge command's gcmd (`_in_cmd`, `_wrap_cmd`), `sub_command` in INDX events with the lock held (`_in_event`), `callback` otherwise, AFC's own where AFC calls the bridge (`_from_afc`, `_lane_runout`). `check_compat.py` now reads the required arguments of every AFC method the bridge calls (`BRIDGE_CALLS`): keep that table in step with the bridge's calls.
- 0.3.10: 0.3.9 missed set_tool_loaded/set_tool_unloaded (its sweep only looked at calls on variables named lane/cur_lane/...; these were on `want`/`cur`). check_compat now also scans the bridge's own source (`--bridge`) for any direct call to a Box Turtle AFC method that requires gcmd, so a call missed by hand is caught on the printer. The stand-ins' signatures are still kept by hand: when AFC changes, compare every method name the bridge calls (direct calls, `_afc(x.name`, getattr strings) against AFC's defs for required arguments, across old and new AFC.
- 0.3.11: a ram the buffer never sees ends with `_lane_home()` (the lane back to its load sensor); a failed AFC homing move (warn ERROR) moves nothing more, as in the calibration.
- 0.3.12: homes before a ram (INDX's tool change homes only X/Y since the fourth open beta update); `fed` (saved as `indx_bridge_fed`) marks a load that stopped in its feed: INDX records that tool empty and sends no filament_state when it is unloaded; `INDX_STOP` counts during the ram.
- The repository is public. Keep the version in three places in step (`VERSION`, `macros/indx_bridge.cfg` `version:`, the guide's `indx_bridge x.y.z`); the tests check it.

## Public suite: things to watch

- **Clog watch** (`indx_clog.py`): reads the load cell against the extruder's commanded speed. A synced lane pushing from behind (buffer at 0.9x/1.1x) is invisible to it. Default mode `warn`. If it warns on lane-fed tools, look at `INDX_CLOG_DUMP` around the finding before changing anything.
- **Print preflight** reads `t<n>_spool` for Spoolman grams. The bridge has `spoolman_link: off`, so INDX never sets the active spool, but the preflight still reads the ids. Since 0.3.13 the bridge writes them (see above). "Fill from Spoolman" is a button on INDX's page and changes nothing by itself.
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

INDX's `F2400` / `F900` without `=` (beta.15) is fixed in the first open beta update.

## Not tested here

Nothing here ran on the printer, AFC or Kalico. These are stand-ins only.

## Next on the printer

- 0.3.13: `INDX_BRIDGE_STATUS` shows `spool <id>` for each lane that has one in AFC, and the INDX page shows the same id for its tool. A small print then starts as before; one that needs more than a spool holds is stopped before heating, naming the grams.
- 0.3.13: `INDX_BRIDGE_UNLOAD LANE=lane1`, then `INDX_BRIDGE_LOAD LANE=lane1`: one push, stopping at the gears, no error.
- With a lane loaded at its sensor and the tool empty, press Load on the INDX page (or `INDX_LOAD TOOL=0 TYPE=PLA`). Expected: `INDX Bridge: lane1 to T0's gears ...`, then `lane1 follows T0's load`, and the load completes.
- Cold pull on a lane-fed tool: `INDX_COLD_PULL TOOL=0`. Expected: the lane rams on the load, then `T0 cold pull, 10 mm in 2 parts` and `65 mm in 9 parts` with the lane following, then `lane1 followed the cold pull back 75 mm`.
- Z not homed (after a restart), a tool in its dock: `INDX_BRIDGE_LOAD LANE=lane1`. Expected: it homes fully first, then pushes the lane, and does not home again.
- `INDX_STOP` in a load's feed, then `INDX_BRIDGE_UNLOAD LANE=lane1`. Expected: INDX heats and pulls out of the gears, then the lane goes home.
