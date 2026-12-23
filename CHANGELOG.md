# INDX Bridge (unofficial): Changes

What changed in each version, newest first, and what to do after updating. The guide is `docs/indx-bridge.md`; "install step" numbers below refer to it. Until 0.3.0 the bridge was called indx-afc; the entries use the current names.

## 0.3.15

The whole bridge read line by line against INDX `suite-beta` 451bd89, AFC main 790e74d (v1.3.0), AFC DEV 3d329be (1.3.5) and Kalico d13618c (no newer commits in any of them on 23 December 2026). None of this has run on a printer yet.

**Filament pushed into still gears.** A push starts with a full-speed part that does not watch the buffer, measured from the load sensor. The bridge started it from there in four cases where the filament was already down the tube. It now marks the lane before every push, pull and way home (`indx_bridge_lost`), clears the mark only when a sensor or a finished load says where the filament is, and takes a marked lane home before it pushes:

- after `INDX_COLD_PULL` (known since 0.3.13);
- after Klipper stopped in the middle of a load, unload or calibration (known since 0.3.13);
- **new:** after a tool was recorded empty by hand (the INDX page, `INDX_SET_MATERIAL TYPE=NONE`, which INDX also asks for after a misload). The next load pushed the whole `dist_hub`: 825 mm too far in the test on AFC's own code;
- **new:** after an Eject that AFC could not finish, of a lane left at its tool's gears by a stopped load.

Also: a stopped push leaves the buffer compressed, which made the next load refuse (`advance switch closed before the push`) before it could go home. It goes home first now, and before a G28, which would have parked the tool and picked it up again onto the filament. A load or calibration into gears that may still hold filament from a load that stopped part way is refused, with what to run.

**Wrong temperature or material.**

- **New:** a load in a paused print set the nozzle to the temperature of an *earlier* pause when that one ended without the bridge seeing a `RESUME` (the print was cancelled, or INDX resumed it itself). A PLA print could go on at the 250 C of the PETG print before it.
- The **Load material** setting replaced a material INDX has no preset for (PCTG loaded and recorded as PETG). It now only fills in for a lane with no material, as the guide said. Such a material is an error that says what to give. Names like `Silk PLA` and `Rapid PETG` are read as PLA and PETG.
- **New:** `INDX_BRIDGE_SYNC COLORS=1` dropped the temperature a tool was loaded at: INDX recorded the preset's, or none, and unloaded at that.

**INDX's commands.**

- **New:** `INDX_STOP` while one tool of `INDX_BRIDGE_LOAD_ALL` formed its tip was not seen until every other tool had loaded too. It now ends the run before the next tool, as INDX's own `INDX_LOAD_ALL` does.
- What INDX refuses once its load runs is asked before the lane moves: the nozzle camera noted on the bed, no preset and no `TEMP=`, a `TEMP=` over the nozzle's rating.
- The print start check put INDX's docks through the tool map a second time, so in a remapped print it checked the wrong lanes.
- `INDX_BRIDGE_CALIBRATE` waits after a long host stall, as INDX's own setup moves do since 451bd89.

**Smaller.** `INDX_BRIDGE_CALIBRATE LANE=ALL` leaves out lanes with an unfinished load, and prints the results it has when a later lane fails. `INDX_BRIDGE_STATUS` shows an unfinished load. `install.sh` says so when it finds no Kalico (it ended without a word).

- Tests: 454 checks, 512 with INDX's files (its own `INDX_STOP` handler too), 58 on AFC's own code. 0.3.14 fails 39 of the new ones.

After updating: restart the Klipper service, not only `RESTART`. If you did a cold pull or marked a tool empty before the update, nothing needs doing: AFC's own record of the lane is used too.

## 0.3.14

- **Without Spoolman the spool ids do nothing at all.** Nothing needed Spoolman in 0.3.13 either, and INDX's print check only stops a print over grams it got from Spoolman, so an unknown amount never stopped one. But an old spool id in AFC's saved lanes still went to INDX, which then asked Moonraker for it at each print start. The bridge now passes ids on only when AFC found Spoolman in Moonraker, and clears the ones it gave INDX when Spoolman is gone.
- **With Spoolman:** the ids are no longer cleared and written again at every Klipper start; the bridge waits for AFC's PREP to read them.
- Tests: INDX's own print check with a 5000 g file and no Spoolman, an old id, a spool Spoolman does not answer for, and no spool on the lane: the print goes on. A start, load, print start and unload on AFC's own code without Spoolman. 380 checks, 434 with INDX's files, 50 on AFC's own code.

## 0.3.13

Checked against the INDX Suite's `suite-beta` 451bd89 (21 December 2026), AFC main 790e74d (v1.3.0) and AFC DEV 3d329be (1.3.5).

- **AFC's spool ids go into INDX.** Each lane's spool id (AFC's `SET_SPOOL_ID`, its panel, a tag reader) is recorded for its tool with `INDX_SET_SPOOL`: at the start, after a load, on `INDX_BRIDGE_SYNC`, and right before INDX's print start reads the ids. INDX's print check then compares what Spoolman says is left on the spool with what the file needs plus 10 %. A lane without a spool in AFC clears only an id the bridge wrote; one typed on the INDX page stays. AFC still tells Spoolman which spool is in use. New setting **Spool ids to INDX** (`spool_ids`, on).
  **New: a print whose spool is short is now stopped before anything heats** (INDX's print check, mode `stop`), also when another tool could take over by spool join. `INDX_PREFLIGHT_SKIP`, then start the print again, lets it through once; `INDX_PREFLIGHT_MODE MODE=warn SAVE=1` only warns.
- **Fixed: a lane that did not get back to its load sensor was reported as back.** When AFC's move home never sees the sensor open (a slipping drive, a snag), AFC gives no error, only "not homed", which the bridge did not look at. It said `back at its load sensor`, and the next load pushed the lane by its whole `dist_hub` from wherever the filament was, into the still gears. Now the lane tries twice, then stops with an error. The bridge remembers it (`indx_bridge_lost` in INDX's saved variables, shown in `INDX_BRIDGE_STATUS`), and a load or calibration brings the lane home before it pushes.
- **Fixed: `did not reach T0's gears` on a push that did.** The buffer's switch is reported to Klipper apart from the homing trigger and can come later. The bridge now waits 0.25 s for it and then nudges the lane up to 3 times 5 mm, as AFC's own load does from 1.3.5. The calibration and the lane's way home wait too.
- **Tests against AFC's own code** (`tests/test_real_afc.py <AFC folder>`, 45 checks): AFC's lanes, unit, buffers, spools, errors, PREP and commands run unchanged, with only the motors, switches, filament and Moonraker pretended. The hand-written stand-in returned an error where AFC gives none, which hid the bug above; it now returns what AFC does. 0.3.12 fails 13 of these checks. Run with AFC main and DEV.
- Tests: 380 checks, 426 with INDX's `indx_remap.py` (and its `indx_preflight.py` next to it).

**Known, not fixed yet:** a load right after `INDX_COLD_PULL` on a lane-fed tool, or after Klipper stopped in the middle of a push, still pushes the whole `dist_hub`. Run `INDX_BRIDGE_UNLOAD LANE=<lane>` first: with the tool recorded empty it only brings the lane home.

After updating: restart the Klipper service, not only `RESTART`.

## 0.3.12

Checked against the INDX Suite's sixth open beta update (`suite-beta`, commit 1aea913, 10 December 2026; the last check was bf0e4f4, 4 December). Extension API still 1.3; every event and command the bridge uses is still there, and its wrap of `INDX_LOAD_FILAMENT` chains with INDX's new one. Four fixes:

- **A load with Z not homed (fourth update).** INDX's tool change now homes only X and Y, and its load then homes everything. The bridge pushes the lane between the two, so that full G28 came with the filament already at the gears: INDX would park the tool for the reference tool and pick it up again onto the filament, a misload. The bridge now homes before it pushes. (The INDX page's Load homes first itself and was not affected; `INDX_BRIDGE_LOAD`, AFC's Load and `LOAD_FILAMENT` were.)
- **A load that stops in its feed** (`INDX_STOP` now ends a load, second update; also a feed that is not detected). INDX records the tool empty while its gears hold the filament. `INDX_BRIDGE_UNLOAD` then pulled the lane home against the closed gears; after `INDX_UNLOAD`, INDX's own advice, the lane stayed where it was and the next load skipped its push. The bridge now remembers such a load (`indx_bridge_fed` in INDX's saved variables, with the temperature): an unload goes through INDX first, hot, the lane goes home after either command, and AFC's Eject is refused until then.
- **`INDX_STOP` during the lane's push** now ends the load once the push is over, before anything heats. The push itself is not cut short.
- **`LOAD_FILAMENT RAM=1` into a tool recorded as loaded** no longer pushes the lane before INDX refuses the load. INDX wants `RELOAD=1` for that now.
- Tests: 364 checks, 406 with INDX's `indx_remap.py`.
- INDX's cold pull is fixed upstream (`F=2400`; see 0.3.5).

After updating INDX: restart the Klipper service, not only `RESTART`.

## 0.3.11

- **A load whose ram does not reach the gears pulls the lane back to its load sensor.** Before, it stopped with the filament partway down the tube (the lane's whole `dist_hub` pushed out), and the only way back was AFC's Eject (`LANE_UNLOAD`), which takes the filament all the way out of the lane. A filament left in the tube also made the next load refuse, its buffer still compressed. Now the message says the lane is back at its load sensor, and the next load starts from there once the path is clear. Typical causes, named in the message: a tip caught at the tool's inlet, a tube not fully in its fitting, `dist_hub` too short.
- **When AFC's homing move itself fails during the ram** (an error, not just no trigger), nothing more moves, as in `INDX_BRIDGE_CALIBRATE`: another homing move would most likely fail the same way. The message points to `AFC.log` and says how to bring the filament back.
- **The guide says what `LANE_UNLOAD` does:** AFC's Eject takes the filament out of the lane, past both its sensors; feed it back in afterwards. The calibration's troubleshooting said to "bring it back" with it.
- Tests: a snag (the ram never reaches the gears) ends with the lane at its load sensor and the next load succeeding once the path is clear; a failed homing move makes no second one. 0.3.10 fails all three. 340 checks, 382 with INDX's `indx_remap.py`.

## 0.3.10

**Fixes the next shutdown on a load with AFC v1.3.0 (and DEV from bc914b1), which 0.3.9 missed. Update before loading a tool.**

- **Shutdown after the ram:** `Internal error on command:"LOAD_FILAMENT"`, `AFCLane.set_tool_loaded() missing 1 required keyword-only argument: 'gcmd'`. 0.3.9 passed AFC's command context to every AFC method it found, but missed `set_tool_loaded` and `set_tool_unloaded` (AFC's record of which lane is in the tool on the head). They are called when the lane sync moves to a loaded tool: after every ram, and at every pickup or park of a loaded tool. Both now get the context.
- **The install check finds such calls by itself:** besides its table of methods, it now reads the bridge's own source and fails on any direct call to a Box Turtle AFC method that requires a command context. Against AFC 1.2.20 and 1.3.0 it fails 0.3.9 on exactly these two, and passes 0.3.10. 0.3.9's own check only knew the methods in its table, which came from the same incomplete search.
- **A load now refuses when the buffer's advance switch is already closed before the push.** The ram stops on that switch, so a buffer left compressed (here, after a snag at the tool's inlet and an eject) made AFC's homing "reach" the gears at once, and the load would have gone on with the filament still in the tube. The load stops before anything moves and says so; `INDX_BRIDGE_CALIBRATE` already did this.
- Tests: the stand-ins take v1.3.0's signatures for these two methods (0.3.9 fails with the printer's exact error), a test for the closed-at-rest load, and two for the new install-check scan. 334 checks, 376 with INDX's `indx_remap.py`.

**On the printer:** `FIRMWARE_RESTART`, then `INDX_BRIDGE_STATUS`. The load stopped after the ram, before INDX's load: T0 is on the head with no filament in its gears, and lane1's filament may be partway down the tube. Bring it back with `LANE_UNLOAD LANE=lane1`, check the buffer's slide moves freely and its advance switch reads open (`QUERY_BUFFER`), update the bridge, then load again.

## 0.3.9

**Fixes a shutdown on every load with AFC v1.3.0 (and AFC DEV from bc914b1, mid-November 2026). Update before loading a tool.**

AFC v1.3.0 includes AFC's fix for Kalico's G-code lock (AFC PR #912): AFC now passes the running command (`gcmd`) through its own methods, and several of them require it. The bridge did not pass it, so:

- **every load stopped Klipper** at the lane's push to the gears: `Internal error on command:"LOAD_FILAMENT"`, `load_then_home() missing 1 required positional argument: 'gcmd'` in `klippy.log`;
- unloads, the lane's way home after an unload, `INDX_BRIDGE_CALIBRATE`, and moving the lane sync at a pickup or park of a **loaded** tool would have stopped Klipper the same way;
- **a spool running out during a print** would have stopped Klipper instead of INDX's spool join taking over (AFC now passes its context to the lane runout handlers the bridge replaces).

0.3.8 made this more likely by asking for AFC v1.3.0; the bridge itself was written against an AFC build from before that change, and its install check only checked that AFC's methods exist, not what they require.

- Every AFC call now passes the right command context: the bridge command's own (a load, an unload, a calibration), `sub_command` inside INDX's events (a tool change, a pickup or park), `callback` from a timer or a sensor. An older AFC, whose `gcmd` is optional, is called as before.
- The AFC methods the bridge replaces (AFC's tool change, load, unload, eject and the lane runout handlers) take AFC's context and hand it on.
- **The install check reads the arguments AFC requires** on each of the 13 methods the bridge calls, and fails naming any the bridge does not pass, before a restart instead of at the first load. Against AFC 1.2.14 (1e400e2), 1.2.20 (bc914b1) and 1.3.0: ok.
- **The tests run twice:** once against the older AFC's methods, once against stand-ins with v1.3.0's signatures, which refuse a missing context and check each one against the G-code lock (a context that would deadlock or be refused under Kalico fails the test). The 0.3.8 bridge fails the second run; 0.3.9 passes both (331 checks, 373 with INDX's `indx_remap.py`).

**If a load stopped Klipper:** `FIRMWARE_RESTART`, then `INDX_BRIDGE_STATUS`. The shutdown came before the lane moved, so the filament is where it was; the tool was picked up empty. Update (`cd ~/indx-bridge && git pull && bash install.sh`, restart the Klipper service), check `INDX_TOOL_MANAGER` names 0.3.9, then load again.

## 0.3.8

AFC released v1.3.0 (5 December 2026). No change to what the bridge does on the printer.

- **AFC's DEV branch is no longer needed.** It was required because AFC main did not pass Kalico's `gcmd` to its homing moves. v1.3.0, AFC's normal install, has that fix, and `check_compat.py` passes in full against it with current Kalico and the INDX Suite public beta. The guide's requirements and install step 3 now ask for AFC v1.3.0 or newer, with `./update-afc.sh -b main` to update (it also moves a DEV install back to main). If you are on AFC DEV from November 2026 or later, nothing has to change: it is the same code.
- **The install check warns before Klipper would fail to start.** Klipper (commit f7e0207c4) changed how motors set up their motion; AFC v1.3.0 handles both ways, older AFC only the old one. Kalico has not taken the change yet. When it does, an AFC older than 1.3.0 stops Klipper at start; the install check now fails with "Update AFC to v1.3.0 or newer before restarting" when it sees that pair. It also names the installed AFC version. New tests: `tests/test_check_compat.py`, which fails against 0.3.7's check.
- The install check's closing line no longer says "update the bridge" for every failure: each failed line says what to do.

## 0.3.7

A review of the code and every document for the public release. No change to what the bridge does on the printer.

- **The install check finds Kalico by itself.** `check_compat.py` without `--klipper` used to look only in `~/klipper`, so the guide's "after an update, run the check" command failed on every line on a printer whose Kalico is in `~/kalico`. It now finds Kalico as `install.sh` does (the running `klipper` service's folder, then `~/klipper`, `~/kalico`, `~/kalico-*`). Run against today's Kalico (d13618c), AFC DEV (bc914b1) and the INDX Suite public beta, every line passes.
- **The zip install in the guide could not work.** It used an `indx-bridge.zip` that was never published; GitHub's own zip is `indx-bridge-main.zip` and unpacks to `indx-bridge-main`. The guide now gives the commands for that zip, for installing and for updating.
- **The README's install order** had you run the installer before setting up INDX, AFC and the buffers, which the installer refuses, and then skip the AFC settings. It now says to do guide steps 1 to 5 first.
- **The guide contradicted itself on cold pulls:** Known Limits still said `INDX_COLD_PULL` is not lane-aware, which 0.3.5 changed. Removed; the list of wrapped commands now includes `_INDX_FIL_LOAD`, `_INDX_COLD_PULL_RUN` and `_TC_LATCH_MOVE`.
- **Updated for the INDX Suite:** `INDX_STATUS` does list the tool manager now, `INDX_RELEASE_TOOL_BY_HAND` asks first (test plan step 8), and the INDX page's Extensions tab names each extension's version.
- **Smaller fixes:** "Going back to the previous version" says how to come back to the newest; Removing the Bridge says what happens to the AFC settings; the README's requirements are no longer listed twice; links point to AFC's new home (AFCProject); the module's header names the cold pull and `INDX_BRIDGE_CALIBRATE`.
- **License:** the code has always said GPLv3 (like Klipper, Kalico, AFC and INDX), but the repository had no license file, so it was not clear anyone could use it. `LICENSE` now has the GPLv3 text.

## 0.3.6

Checked against the INDX Suite public beta (the `suite-beta` branch of BondtechAB/INDX, commit bf0e4f4, 4 December 2026), the public successor of the closed betas. No change to what the bridge does; it works with the public beta as it is.

- **Checked and fine:** `check_compat.py` and the tests against the suite's `indx_remap.py` pass (183 checks). Extension API is still 1.3 (`api_minor` 3), and every INDX event the bridge listens to is still sent. Every command it wraps is still there and called the same way: `LOAD_FILAMENT` (alias), `_INDX_FIL_LOAD` (from `INDX_LOAD`, `INDX_LOAD_ALL`, the menu and the setup), `INDX_LOAD_FILAMENT`, `_INDX_UNLOAD_PULL`, `_INDX_COLD_PULL_RUN` and `_TC_LATCH_MOVE`. INDX still steps aside for the bridge's `M104`/`M109` (`owns_temp_commands`) and Spoolman (`spoolman_link: off`), and leaves `CHANGE_TOOL` to AFC. The suite's installer puts INDX's modules in Kalico's `klippy/plugins/`, which the bridge's installer already follows. Its new step that relinks extensions in `indx/ext/` only touches links into INDX's own `extensions/` folder, so the bridge's link is left alone.
- **Fixed: the version INDX shows for the bridge.** INDX reads it from the `version:` line in `macros/indx_bridge.cfg`, which had said `0.3.2` since 0.3.2. So `INDX_TOOL_MANAGER`, `INDX_STATUS` and the suite's support log named 0.3.2 whatever was installed, and the guide's "check the version after an update" step looked like a failed update. It now says 0.3.6, and a test keeps it equal to the module's `VERSION` (0.3.5 fails it).
- **Still in the public beta (INDX, not the bridge):** `_INDX_COLD_PULL_RUN` still writes `F2400` / `F900` without `=` (see 0.3.5).
- **New in the suite, to watch on the printer:** the clog watch reads the load cell while extruding and knows nothing about a lane pushing from behind. Its default is `warn`, so at worst you get false warnings, not pauses.

To move from the closed beta to the public suite, follow Bondtech's `docs/beta-install.md` ("Coming From the Closed Beta"), then `cd ~/indx-bridge && git pull && bash install.sh`, restart the Klipper and Moonraker services, and check that `INDX_TOOL_MANAGER` names `indx_bridge 0.3.6`.

## 0.3.5

- **Cold pull on a lane-fed tool: the lane follows the pull.** INDX's cold pull (`_INDX_COLD_PULL_RUN`) pulls about 75 mm back as latch moves, and INDX unsyncs the lane for them. The tool pushed that filament back into a lane standing still. The bridge now wraps `_INDX_COLD_PULL_RUN` and, only inside it, `_TC_LATCH_MOVE`: each move back runs in parts (`unload_chunk`) with the lane following, as the unload does. Every other latch move passes straight on. The lane is not taken home afterwards, so a wide plug does not have to travel the tube. The console says where the plug is and how to bring it back (`INDX_BRIDGE_UNLOAD`). The unload's chunked pull is now one helper shared by both.
- **Found in INDX beta.15 (not the bridge):** `_INDX_COLD_PULL_RUN` writes its pull as `_TC_LATCH_MOVE E=-10 F2400 I=99` and `... F900 I=99`, with `F` missing `=`. Klipper's parser for named commands rejects that as "Malformed command", so INDX's cold pull may stop at the pull on any printer. Not checked against Kalico's source; worth reporting to Bondtech. The bridge reads `E`/`F` from the command, so it follows correctly once INDX writes `F=`.

## 0.3.4

A second pass over 0.3.3 against INDX v1.0-beta.15.

- **INDX's "a tool change is running" hint is now read by its code.** Beta 15's API 1.3 gives each reason a code. The bridge skips the `changing` code, which is unreliable from inside its own command (Klipper is always busy there), instead of matching INDX's English sentence. Older betas without codes still match the sentence. A reworded sentence would have made the bridge refuse every load.
- **Test for beta 15's real load order.** `INDX_LOAD` after "Filament is in" and `INDX_LOAD_ALL` now pick up the tool, feed 5 mm cold (`_INDX_LOAD_GRAB`) and move to the purge spot before `_INDX_FIL_LOAD SPOT=0`. The test checks that the bridge rams without a second pickup, so the head stays at the spot and the purge lands there. That was already the behavior; it is now tested. On a lane-fed tool, the 5 mm grab spins on empty gears (harmless, INDX's message about it is just not true there).
- **Rechecked with no change needed:** the clash check does not see the bridge (its one macro shares no name with an INDX macro). Each other command the bridge wraps (`CHANGE_TOOL`, `INDX_LOAD_FILAMENT`, `_INDX_UNLOAD_PULL`, `INDX_RUNOUT`, `_INDX_REMAP_JOINED`) is still called the same way. On older betas, `INDX_BRIDGE_STATUS` does not report the absent `_INDX_FIL_LOAD`.
- **Known gap, not new in beta 15:** `INDX_COLD_PULL` on a lane-fed tool. Its pull (`_INDX_COLD_PULL_RUN`, about 75 mm back) goes through `_TC_LATCH_MOVE` with the lane standing still, and the bridge does not follow it or take the lane back afterwards. Until that is handled, do a cold pull with the lane unloaded (`INDX_BRIDGE_UNLOAD`) and the filament fed by hand.

## 0.3.3

Checked against INDX v1.0-beta.15 (betas 13, 14, 14.1, 14.2 and 15 since 12.1). `check_compat.py` and the tests against beta.15's `indx_remap.py` pass (171 checks). One fix needed:

- **INDX's own Load buttons no longer pushed the lane (beta.15).** Beta 15 moved INDX's load into an inner macro, `_INDX_FIL_LOAD`, so that a `LOAD_FILAMENT` of the printer's own cannot replace it. `LOAD_FILAMENT` is now a thin alias, and `INDX_LOAD`, `INDX_LOAD_ALL`, the INDX page's Load buttons, the setup's load step, the cold pull and the LCD menu call `_INDX_FIL_LOAD` directly. Those bypassed the bridge's wrapped `LOAD_FILAMENT`: INDX picked up the tool and fed with no filament rammed to the gears and the lane not following, ending in `filament load was not detected`. The bridge now wraps `_INDX_FIL_LOAD` the same way. `LOAD_FILAMENT` and `INDX_BRIDGE_LOAD` still ram once (the inner wrap passes straight through inside a bridge load). Before beta.15 there is no `_INDX_FIL_LOAD` and nothing changes. A new test covers it; 0.3.2 fails it.
- **Checked and fine:** every INDX event the bridge listens to is still sent; `_INDX_UNLOAD_PULL` still runs through `_TC_LATCH_MOVE` (and `INDX_UNLOAD TOOLS=all`, beta 14, unloads through it tool by tool); `_INDX_FIL_LOAD` still feeds with `INDX_LOAD_FILAMENT`, where the bridge syncs the lane. Extension API 1.3 (`api_minor` 3) only adds fields for screens. INDX's new check for macros of your own with an INDX macro's name (`INDX_MACRO_CHECK`) reads the config files, not Python commands, so the bridge's wrapped commands do not trigger it and do not stop a print start.
- `check_compat.py` notes when INDX's loads go through `_INDX_FIL_LOAD`.

After updating INDX to beta.15: restart the Moonraker and Klipper services (not only `RESTART`), run `check_compat.py`, and look at the console for INDX's "macro of your own" warning: it would mean a `LOAD_FILAMENT` or similar in your `printer.cfg`, not the bridge. If the nozzle camera step ran, `INDX_CAM_OFF_BED` before homing (INDX's own new guard).

## 0.3.2

Checked against INDX v1.0-beta.12.1. Every name, command, event and latch move the bridge uses is still there (`check_compat.py` and the tests against beta.12.1's `indx_remap.py` pass). Beta 12 changed nothing for extensions; beta.12.1 brings extension API 1.1 and 1.2 (`api_minor` 2). What that means here:

- **A tool change a Klipper error ends now sends one `tool_state`** (API 1.1), from inside Klipper's error handling and before INDX syncs back what an interrupted latch move had unsynced. The bridge matched the lanes right there, and INDX's sync back then put the old lane back on the extruder: after a park that died mid-latch, the lane of a tool that may already be in its dock followed the extruder until the next event. Inside a latch move the bridge now leaves it and runs `INDX_BRIDGE_SYNC QUIET=1` once the failed command has unwound, under the G-code lock (no G-code from the handler, as INDX asks). A new test covers it; the old bridge fails it.
- **`resume` with `REDONE`** (API 1.1): the redone change sends its own pickup and park events, which the bridge already follows. Nothing to change.
- **`latch_guard`** (API 1.1): INDX enforces it itself on the full install, and the bridge's unload pull runs through `_TC_LATCH_MOVE`, which the guard counts as INDX's. Nothing to change.
- **INDX is asked before a lane moves** (API 1.2's `screen.actions`). `INDX_BRIDGE_LOAD`, `INDX_BRIDGE_UNLOAD` and the wrapped `LOAD_FILAMENT` (INDX's page, a touch screen) read INDX's own hint for that tool first: a dock not measured, a tool that may be half on the head, a tool change a restart cut off, a tool without heating, INDX still starting up. When INDX would refuse, the bridge stops with INDX's reason before it pushes the lane, instead of ramming filament into a tool INDX then will not load. `INDX_BRIDGE_LOAD_ALL` and `INDX_BRIDGE_UNLOAD_ALL` leave such tools out and name them. The hints are only a first check: INDX's command still decides. "A tool change is running" is not used, since INDX reads it as Klipper being busy, which it always is inside the bridge's command. Before beta.12.1 (`api_minor` below 2) nothing changes.
- **`screen` for touch screens** (API 1.2): its `change` action sends `_INDX_CHANGE_TOOL TOOL=n` when a tool manager owns `T<n>`, and its `load` sends `INDX_LOAD` / `LOAD_FILAMENT`. All of these reach the bridge through INDX's events and the wrapped `LOAD_FILAMENT`, as INDX's own page does.

After updating INDX to beta.12.1, restart Moonraker and Klipper as Bondtech's notes say (not only `RESTART`), then run `check_compat.py`.

## 0.3.1

- **One spelling for the name in messages.** Console messages start with `INDX Bridge:` (0.3.0 printed `INDX-Bridge:`), the same as the name everywhere else. The name is used in three forms only: `INDX Bridge` in text and messages, `indx-bridge` for the folder, repository and zip, `indx_bridge` / `INDX_BRIDGE_*` in the configuration and commands.
- The module's class is `IndxBridge` (it was still `IndxAfc` inside). Nothing else changes.

## 0.3.0

- **Renamed from indx-afc to INDX Bridge (unofficial).** Every name changes, with no old command names kept; see *Moving from indx-afc* under Updating the Bridge in `docs/indx-bridge.md`. The installer removes the old links and renames `[indx_afc]` in your configuration; the bridge carries the page settings and a pushed lane over at its first start.
- No change in what the bridge does. (The older entries below use the new names.)

## 0.2.11

- **A lane pushed to its tool but not loaded is remembered across a restart** (`indx_bridge_rammed` in INDX's saved variables). After a failed load the next `INDX_BRIDGE_LOAD` skips the push and goes straight to INDX's feed with the lane following, as before, but now also after a Klipper restart. Without this, a restart in between made the bridge push again from the start, and AFC's push begins with a full-speed move that does not watch the buffer, into filament already at the tool. The mark clears when the tool loads, when the lane is unloaded or ejected, or when the lane no longer has filament.
- **Found on a printer: a 3 mm inside-diameter tube to the tool.** Over about 2 m the tip arrived off-center and caught at the tool's inlet; the buffer's advance switch closed there, so the push and the calibration both stopped short of the gears, and INDX reported `filament load was not detected ... (0.0 J load energy)`. A second `INDX_BRIDGE_LOAD` got it in. Use 2 mm inside-diameter tube from the buffer to the tool (Requirements).

## 0.2.10

- **A false warning with AFC DEV:** `set map: T0 in [AFC_stepper lane1] (now ('T0',))`. AFC DEV keeps a lane's `map` as a list, AFC main as text; the bridge's check now reads both.
- **The lane's motor is switched on whenever the bridge syncs the lane.** A synced lane whose motor is off follows nothing, and AFC switches a lane's motor off after many of its own moves.

## 0.2.9

- **The lane did not follow INDX's load feed.** Found on a printer: after the ram, lane 1 stood still while T0's extruder fed, so the filament never reached the melt zone and INDX stopped with `filament load was not detected after 124.9 mm (0.0 J load energy)`. AFC skips a sync when its own record says the lane is synced already, and something had unsynced the lane's stepper in Klipper without AFC knowing. The bridge now syncs the lane right before INDX's feed (`INDX_LOAD_FILAMENT`), checks in Klipper itself that the lane is on the extruder's motion queue, syncs it again if not, and stops before feeding if it still is not. Each bridge load now says `INDX Bridge: lane1 follows T0's load` just before the feed.
- The same check is used whenever the bridge keeps a lane synced.

## 0.2.8

- **AFC DEV's Eject failed with `takes 2 positional arguments but 3 were given`.** AFC DEV passes more arguments to `LANE_UNLOAD`, `TOOL_LOAD`, `TOOL_UNLOAD` and `CHANGE_TOOL` than AFC main did (`gcmd`, and for loads `load_to_gears` and `restore_temp`), some by position. The bridge's stand-ins for those four now take any extra arguments and pass them on to AFC where AFC's own code runs.
- Checked against AFC DEV 1e400e2 (November 2026): every name the bridge uses is there.

## 0.2.7

- **The cause of the first calibration failure was found.** It was not the bridge: AFC main calls Kalico's `manual_home` without the `gcmd` argument current Kalico requires, so every AFC homing move fails, AFC's own loads and unloads included. AFC DEV has the fix. Requirements and install step 3 now say to use AFC DEV, with the commands to switch.
- **The install check tests for it** and fails with "Update AFC to its DEV branch" when the installed AFC and Kalico do not match.

## 0.2.6

- **`INDX_BRIDGE_CALIBRATE` homes at AFC's calibration speed.** 0.2.5 homed toward the buffer at AFC's long-move speed, which AFC itself never does (its own calibration and ram home at the short-move speed). (The first failure on a printer turned out to have another cause: see 0.2.7.)
- **When AFC's homing move fails, the calibration stops** and says what to do, instead of starting a second homing move back to the load sensor, which failed the same way.

To update from 0.2.5: Updating the Bridge in the guide, then run the calibration again. To update from older: the same, plus the 0.2.5 notes.

## 0.2.5

- **`INDX_BRIDGE_CALIBRATE`** measures each lane's path to its tool's gears and saves `dist_hub`, so there is no tape measure step (install step 13). It works the way the ram does, against the buffer's advance switch, with the tool empty on the head and the lane unsynced, and leaves the filament back at the load sensor.
- **The guide was wrong about a long `dist_hub`.** It said a few cm too long did no harm. With AFC's default `load_then_home`, the ram moves `dist_hub` minus 20 mm without watching the buffer, so too long drives the filament into the gears at full speed. The calibration saves a value 35 mm under the measured path; set by hand, keep it 30 to 50 mm under.
- **The guide reviewed** for contradictions and repetition. Install steps are renumbered (14 steps: spools in at 12, calibration at 13), `dist_hub` is explained once under AFC Settings, the buffer fallback rules once under AFC Settings, and `[AFC_prep] enable: False` is consistently a setting to make. Updating the bridge has its own section.

## 0.2.4

Checked against INDX v1.0-beta.11. Every name, command, event and latch move the bridge uses is still there; the latch sync and the event delivery are the same code as beta.7's, the extension API is unchanged (level 1, `indx_extension.py` identical), and the three spool join bugs stay fixed. One fix:

- **The print's feedrate after a tool change.** Beta.11's `CHANGE_TOOL` and `T<n>` pass `KEEP_F=1`, so the change puts back the feedrate it was called at (a slicer may leave the `F` out of its next travel). The bridge sends `CHANGE_TOOL TOOL=<n>` and AFC's `T<n>` to INDX's change directly, so it now passes `KEEP_F=1` too. Without it the first move after each change could run at the change's speed. Older betas ignore it.

Checked and fine with the bridge:

- **INDX's status is built key by key** (beta.11). The bridge reads it with `.get()`, which builds the key.
- **What a running print cannot take.** Of the commands the bridge sends, only `INDX_UNLOAD` and `INDX_PRIME_TEST` are refused, and only while a print runs; the bridge unloads and prime-tests only with no print running or a paused one, and never sets a loaded tool's material to empty.
- **The latch at rest** (an empty head's latch closes when idle) and every other latch move run through `_TC_LATCH_MOVE` or `SG_HOME_E`, which unsync the lanes.
- **RESUME runs INDX's hook through Mainsail's and Fluidd's `_CLIENT_VARIABLE`.** The bridge's resume calls the same RESUME underneath, so the hook still runs.
- **The startup gate.** For about 5 s after a restart INDX refuses tool changes; an `INDX_BRIDGE_LOAD` then stops at the pickup, before any lane moves. Try again.

After updating INDX to beta.11, restart Moonraker and Klipper as Bondtech's notes say, then run `check_compat.py`.

## 0.2.3

Two safety checks taken from another AFC-on-INDX build (`afc-indx-beta-20261116-2`, see `afc-indx-build-review.md`):

1. **Nozzle rating on `M104`/`M109`.** INDX's tool change and load refuse a temperature above the nozzle's rating, but `INDX_SET_TEMP`, where `M104` and `M109` go, does not, so only the heater's `max_temp` stopped a slicer `M104 S320`. The bridge now refuses anything above `nozzle_max_temp` (from `printer.indx_api`, else INDX's constants, else 300 C). Outside a print: an error, nothing heated. In a print: nothing heated, a note on the INDX page, and the print pauses (`RESUME` or cancel after fixing the slicer).
2. **A lane that feeds a tool without a hotend** (`no_heat_tools`) stops Klipper's start with a config error naming the lane and the tool.

## 0.2.2

Checked against INDX v1.0-beta.7. Nothing broke: every name, command, event and latch move the bridge uses is unchanged, and the latch sync code is the same as beta.6's. What beta.7 changes, and what that means here:

- **Runouts under a tool manager.** Beta.7 leaves every runout to a registered tool manager: no pause and no spool join from INDX. The bridge registers as one (for the latch sync) but feeds the tools rather than owning them, and it already tells INDX's spool join to treat it that way. So INDX's spool join still decides, as before. The tests now check this against beta.7's real code; with that part of the bridge turned off, 24 checks fail.
- **The three spool join bugs are fixed in beta.7.** The bridge sees that and stands its workarounds aside (`INDX_RUNOUT`, `_INDX_REMAP_JOINED`, the runout during a pickup). On beta.5 and beta.6 they stay in place.
- **The retraction guard** (beta.7 holds back retractions right after a pickup while the latch is in mesh) does not touch the bridge: its unload pull runs through INDX's own `_TC_LATCH_MOVE`, the guard counts that as INDX's, and the lane ram moves only the lane.
- **Filament presets** are read from `printer.indx_api` (beta.7), with `LOAD_FILAMENT`'s variable as the fallback.
- `check_compat.py` notes beta.7's runout hand-off.

Do not list runout sensors under `[indx_remap] runout_sensors` with the bridge: it gives the lanes' sensors to INDX itself.

## 0.2.1

Checked against INDX v1.0-beta.6. The bridge's names, commands and events are all still there, every beta.6 latch move unsyncs the lanes, and the three spool join bugs are still in beta.6 (the workarounds stay, and the patch applies to beta.6 unchanged). Two fixes:

1. **The tool on the head changed by hand** (seat, release, forget; beta.6 puts these on the INDX page) left the old lane synced, or the new one unsynced, until the next tool change. The bridge now follows every change of INDX's tool on the head (its `tool_state` event).
2. **A stopped park** (beta.6 keeps the tool recorded on the head, not verified, when it may be in its dock) would have synced that tool's lane. It now stays unsynced until you say what is on the head.

Also: `check_compat.py` checks the latch sync in INDX's macros and the two names the fixes use; the settings card's place on beta.6's new page.

After updating INDX to beta.6, run its lock force step again as its notes say (`INDX_CAL_LOCK CONFIRM=1`, every tool unloaded: `INDX_BRIDGE_UNLOAD_ALL` first), then load again with `INDX_BRIDGE_LOAD_ALL`.

## 0.2.0

Found reviewing 0.1 against beta.5, current AFC and current Kalico:

1. **Unload pull** left 65 mm pushed into a stationary lane (the pull is a latch move). Now in parts with the lane following.
2. **AFC's PAUSE/RESUME wrappers** added a Z hop and restored a stale position and offsets around INDX's. Their moves are taken out.
3. **AFC took `M104`/`M109` back** when its start ran after the bridge's. Now re-checked for 12 s and on every `INDX_BRIDGE_SYNC`.
4. **AFC owns `CHANGE_TOOL`**, so INDX's `CHANGE_TOOL TOOL=n` failed. Now passed through.
5. **Start-up reconcile** ran outside Kalico's G-code lock, which Kalico refuses. Now inside it.
6. **INDX's own load buttons** fed air (no ram). `LOAD_FILAMENT` is wrapped.
7. **Spool join needed a file patch** to INDX. Now a runtime shim: nothing in the INDX checkout changes, updates stay clean.
8. **Three INDX beta.5 lock/logic bugs** are worked around (see `docs/spool-join-review.md`); `patches/indx-remap-beta5-fixes.patch` is the same as a patch, for Bondtech. You do not need to apply it.

New: settings card, paused-print reload, load/unload all, print start lane check, color sync, prime test option, `check_compat.py`, installer finds Kalico.
