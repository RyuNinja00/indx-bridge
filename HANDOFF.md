# Handoff

Where the bridge stands, for the next session.

## Current state (0.3.15, 2026-12-23)

- 0.3.15: a line-by-line review against INDX `suite-beta` 451bd89, AFC main 790e74d (v1.3.0), AFC DEV 3d329be (1.3.5), Kalico d13618c. The five known bugs of 0.3.13 are fixed, and six new ones found by it (`CHANGELOG.md`). Not run on the printer yet.
- **`lost` (saved as `indx_bridge_lost`) is the rule for every lane move now:** set before a push, a pull and the way home; cleared by the load sensor (`_lane_home`), at the gears (`_pickup_and_ram`, together with `rammed`), and by a finished load. `_in_tube` asks it, plus AFC's own `lane.loaded_to_hub`, before every push. **A new code path that moves a lane must set it first.** `rammed` and `lost` never both count: `lost` wins.
- `_ev_filament_state` with LOADED=0 and no pull of the bridge's behind it means "recorded empty by hand": `lost`.
- `fed` (a load that stopped in its feed) blocks a ram and a calibration (`_check_fed`), not a plain retry of the load (the lane is still `rammed` then).
- `_preflight`: what INDX's `_INDX_FIL_LOAD` refuses that `screen.actions` does not say. When INDX adds a refusal there, add it here.
- `resume_temp` is (pause id, target): `_pause_id` is the file, its position and the tool on the head.
- `INDX_BRIDGE_LOAD_ALL` drives INDX's `_INDX_LOAD_STOP` with CHAIN=1 as `INDX_LOAD_ALL` does. The tests run INDX's real `LoadStop` (`indx_api.py` next to the `indx_remap.py` you give them).
- 0.3.14: the user has no Spoolman. `_lane_spool` gives 0 for every lane while `afc.spoolman` is None, and `_sync_spools` waits for `afc.prep_done`. Unknown grams must never stop a print.
- `tests/test_real_afc.py <AFC folder>` (58 checks) runs the bridge against AFC's own modules. `tests/real_afc.py` is the pretend printer under them: a small config loader, Klipper's modules as far as AFC uses them, filament with a path and a buffer, late switch reports (`world.lag`), a slipping lane (`slip_back`), a failing homing move (`world.failing`), Spoolman spools (`Moonraker.spools`). When a new AFC needs something Klipper has and the stand-in lacks, it fails with an AttributeError in AFC's code: add it there. **When AFC changes, run this first**, then bring `tests/fakes.py` in line with anything it shows.
- `tests/fakes.py` holds what used to be the first half of `test_indx_bridge.py`.
- Spool ids: `_sync_spools`, from `INDX_BRIDGE_SYNC`, a load, and the wraps of `INDX_REMAP_PLAN` and `INDX_PREFLIGHT` (`INDX_REMAP_PLAN` fetches the spools and caches them for the check, so `before_prime` is too late). `indx_bridge_spools` is what the bridge wrote, so an id typed in INDX is not cleared.

**Known limits, left as they are:**

- `LANE_MOVE` by hand is not tracked.
- A load that fails in a paused print leaves the head where INDX's load left it, not at the pause park.
- AFC's `HUB_LOAD` never ends on a `hub: direct` lane (AFC's own code waits for a hub that is not there). Nothing in the bridge calls it.
- AFC's Eject after a failed load is refused with "or the Unload button", which does nothing then. The user chose to leave it (11 December).
- `before_prime`'s `DOCKS` as docks is checked against the open beta only, not the closed ones.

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

- 0.3.15, first: T0 loaded, `INDX_COLD_PULL TOOL=0`, then `INDX_BRIDGE_LOAD LANE=lane1`, a hand on the emergency stop. Expected: `lane1's filament is somewhere in its tube: back to its load sensor first`, the lane runs home, then one push that stops at the gears.
- 0.3.15: `INDX_BRIDGE_LOAD_ALL` with two empty tools, `INDX_STOP` while the first forms its tip. Expected: the first finishes, the second is not picked up.
- 0.3.13: `INDX_BRIDGE_STATUS` shows `spool <id>` for each lane that has one in AFC, and the INDX page shows the same id for its tool. A small print then starts as before; one that needs more than a spool holds is stopped before heating, naming the grams.
- 0.3.13: `INDX_BRIDGE_UNLOAD LANE=lane1`, then `INDX_BRIDGE_LOAD LANE=lane1`: one push, stopping at the gears, no error.
- With a lane loaded at its sensor and the tool empty, press Load on the INDX page (or `INDX_LOAD TOOL=0 TYPE=PLA`). Expected: `INDX Bridge: lane1 to T0's gears ...`, then `lane1 follows T0's load`, and the load completes.
- Cold pull on a lane-fed tool: `INDX_COLD_PULL TOOL=0`. Expected: the lane rams on the load, then `T0 cold pull, 10 mm in 2 parts` and `65 mm in 9 parts` with the lane following, then `lane1 followed the cold pull back 75 mm`.
- Z not homed (after a restart), a tool in its dock: `INDX_BRIDGE_LOAD LANE=lane1`. Expected: it homes fully first, then pushes the lane, and does not home again.
- `INDX_STOP` in a load's feed, then `INDX_BRIDGE_UNLOAD LANE=lane1`. Expected: INDX heats and pulls out of the gears, then the lane goes home.
