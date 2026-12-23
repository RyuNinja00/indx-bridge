#!/usr/bin/env python3
# Tests for klipper_extras/indx_bridge.py against fake Klipper, AFC and INDX
# objects.
#   python3 tests/test_indx_bridge.py
#   python3 tests/test_indx_bridge.py ~/INDX_V1/klipper_extras/indx_remap.py
#       also runs the spool join tests against INDX's real indx_remap.py
#
# The fakes follow the interfaces the bridge uses (AFC main 5ea84ea / DEV
# 7324836, INDX v1.0-beta.5, Kalico 991e182):
#  - gcode: Kalico's lock. run_script takes the G-code lock, so inside a
#    command it never returns (here: Deadlock); run_script_from_command
#    outside the lock is refused. register_command wraps a handler, as Kalico
#    does for extended commands.
#  - INDX's macros as commands: LOAD_FILAMENT, INDX_UNLOAD and its
#    _INDX_UNLOAD_PULL, _TC_LATCH_MOVE (which unsyncs the lanes at Klipper
#    level, as indx_api does for a tool manager), the events.
#  - AFC: lanes, units, function, error (PAUSE/RESUME), T<n> registration.
# They do not prove the printer behaves; they check the bridge calls the
# right things in the right order and never waits on its own lock.

import os
import sys
import types

from fakes import *         # noqa: F401,F403
from fakes import HERE, NEW_AFC, CTX, LOG, ALL_LOG, FAILS   # noqa: F401


def run_all():
    # ---- startup ----
    p, afc, api, remap, b = setup()
    g = p.gcode
    check("ready: on, with INDX's manager registration", b.enabled)
    check("ready: a correct AFC config has no warnings", not b.warnings, b.warnings)
    check("ready: AFC's enums found through the lane's class", b.enums[0] is SpeedMode)
    check("ready: AFC's methods redirected", all(n in vars(afc) for n in ("CHANGE_TOOL", "TOOL_LOAD", "TOOL_UNLOAD", "LANE_UNLOAD"))
          and b.orig["CHANGE_TOOL"].__func__ is AFC.CHANGE_TOOL)
    check("ready: M104/M109 are the bridge's again after AFC took them at its ready",
          g.ready_gcode_handlers["M104"] is b.temp_fns["M104"] and g.ready_gcode_handlers["M109"] is b.temp_fns["M109"])
    check("ready: the bridge's commands all in place", b._commands_state() == [], b._commands_state())
    prev = dict(b.prev)
    g.cmd("INDX_BRIDGE_SYNC")
    g.cmd("INDX_BRIDGE_SYNC")
    check("ready: checking again does not wrap a command twice", b.prev == prev)
    g.register_command("M104", None)
    g.register_command("M104", lambda gc: None)
    check("status: a command taken by someone else is reported", b._commands_state() == ["M104"], b._commands_state())
    g.cmd("INDX_BRIDGE_SYNC")
    check("sync: takes it back", b._commands_state() == [])
    g.cmd("INDX_BRIDGE_STATUS")
    check("status prints", any("INDX Bridge %s: on" % indx_bridge.VERSION in m for m in g.info), g.info[-1:])
    check("get_status for macros and the page", b.get_status(0)["enabled"] and b.get_status(0)["sensors"]["0"] == "lane1_prep")

    def bad(p2, afc2):
        afc2.lanes["lane2"].hub = "Turtle_1"
        afc2.lanes["lane3"].map = "T7"
        afc2.ext.tool_start = "PA1"
        afc2.home_to_tool = False
        p2.objects["AFC_prep"] = types.SimpleNamespace(enable=True)
    p2, afc2, _, _, b2 = setup(pre=bad)
    w = b2.warnings
    check("ready: a shared hub is flagged", any("lane2: set hub: direct" in x for x in w), w)
    check("ready: a lane T number not matching its dock is flagged", any("lane3: set map: T2" in x for x in w), w)
    check("ready: no ram sensor is flagged", any("pin_tool_start: buffer" in x for x in w), w)
    check("ready: home_to_tool off is flagged", any("home_to_tool" in x for x in w), w)
    check("ready: AFC_prep's lane test at every start is flagged", any("AFC_prep" in x for x in w), w)

    # ---- sync follows the tool on the head ----
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    sv.update({"t0_material": "PLA", "t1_material": "PETG", "t2_material": "NONE", "t3_material": "PLA"})
    g.cmd("_INDX_CHANGE_TOOL TOOL=1")
    check("pickup T1 (loaded): only lane2 synced, and it is AFC's loaded lane",
          synced(afc) == ["lane2"] and afc.ext.lane_loaded == "lane2", synced(afc))
    g.cmd("_INDX_CHANGE_TOOL TOOL=3")
    check("change T1 -> T3: only lane4 synced", synced(afc) == ["lane4"], synced(afc))
    check("the parked lane counts as loaded for AFC, not empty", afc.lanes["lane2"].status == AFCLaneState.LOADED)
    g.cmd("_INDX_CHANGE_TOOL TOOL=2")
    check("pickup an empty tool (INDX records NONE): nothing synced", synced(afc) == [] and afc.ext.lane_loaded is None, synced(afc))
    lm = [l for l in LOG if l.startswith("latch move")]
    check("no lane follows any latch move", len(lm) == 5 and all(l.endswith("following=none") for l in lm), lm)

    # ---- beta.6: the tool on the head changed outside a tool change ----
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    sv.update({"t0_material": "PLA", "t1_material": "PETG", "t2_material": "NONE", "t3_material": "PLA"})
    g.cmd("_INDX_CHANGE_TOOL TOOL=1")
    p.indx.by_hand("release")
    check("released by hand (INDX_RELEASE_TOOL_BY_HAND): no lane synced, AFC has none loaded",
          synced(afc) == [] and afc.ext.lane_loaded is None, (synced(afc), afc.ext.lane_loaded))
    p.indx.by_hand("seat", 3)
    check("seated by hand (INDX_SEAT_TOOL_BY_HAND TOOL=3, loaded): lane4 synced",
          synced(afc) == ["lane4"] and afc.ext.lane_loaded == "lane4", (synced(afc), afc.ext.lane_loaded))
    p.indx.by_hand("forget")
    check("forgotten (INDX_FORGET_TOOL): no lane synced", synced(afc) == [], synced(afc))
    p.indx.by_hand("seat", 2)
    check("seated by hand, an empty tool: no lane synced", synced(afc) == [], synced(afc))
    g.cmd("_INDX_CHANGE_TOOL TOOL=0")
    p.indx.by_hand("stopped_park")
    check("stopped park (beta.6, T0 kept on the head, not verified): lane1 unsynced, it may be in its dock",
          synced(afc) == [] and afc.ext.lane_loaded is None, (synced(afc), afc.ext.lane_loaded))
    g.cmd("INDX_BRIDGE_SYNC")
    check("stopped park: INDX_BRIDGE_SYNC does not sync the suspect tool's lane either", synced(afc) == [], synced(afc))
    p.indx.by_hand("seat", 0)
    check("stopped park, then INDX_SEAT_TOOL_BY_HAND TOOL=0 LOCKED=1: lane1 synced again", synced(afc) == ["lane1"], synced(afc))
    g.cmd("_INDX_CHANGE_TOOL TOOL=3")
    p.indx.by_hand("stopped_park")
    p.indx.by_hand("forget")
    g.cmd("_INDX_CHANGE_TOOL TOOL=1")
    check("stopped park, INDX_FORGET_TOOL, then a pickup of T1: lane2 synced", synced(afc) == ["lane2"], synced(afc))
    lm = [l for l in LOG if l.startswith("latch move")]
    check("by hand too: no lane follows a latch move", lm and all(l.endswith("following=none") for l in lm), lm)

    # ---- beta.12.1 (API 1.1): a change a command error ended mid-latch ----
    # INDX sends one tool_state from Klipper's error handling, then syncs
    # back what the latch move had unsynced (latch_restore).
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    sv.update({"t0_material": "PLA", "t1_material": "PETG", "t2_material": "NONE", "t3_material": "PLA"})
    g.cmd("_INDX_CHANGE_TOOL TOOL=0")
    held = [l for l in p.indx.lanes() if l.kl_synced]
    for l in held:
        l.kl_synced = False             # latch_release
    api.latch_depth = 1
    sv["active_tool"], sv["seat_suspect"] = 0, 0    # the park died: T0 may be in its dock
    p.indx.ev("tool_state", tool=0, state="attention", active=0)
    check("tool_state inside a failed latch move: the bridge does not match the lanes there and then",
          p.indx.following() == "none", p.indx.following())
    for l in held:
        l.kl_synced = True              # INDX's latch_restore after the error
    api.latch_depth = 0
    p.reactor.run()
    check("after INDX's sync back: the bridge matches the lanes (the suspect tool's lane does not follow)",
          p.indx.following() == "none" and synced(afc) == [], (p.indx.following(), synced(afc)))

    p, afc, api, remap, b = setup(manager=False)
    p.objects["save_variables"].allVariables["t1_material"] = "PLA"
    p.gcode.cmd("_INDX_CHANGE_TOOL TOOL=1")
    check("INDX has no manager: bridge off, no lane ever synced", not b.enabled and synced(afc) == [], synced(afc))
    check("INDX has no manager: warned", any("NOT be synced" in w for w in b.warnings), b.warnings)
    r = err(lambda: p.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane1"))
    check("INDX has no manager: loads refused", r and "tool manager" in r, r)

    def stale(p2, afc2):
        afc2.ext.lane_loaded = "lane1"
        afc2.lanes["lane1"]._synced_to_extruder = afc2.lanes["lane1"].kl_synced = True
        p2.objects["save_variables"].allVariables.update({"active_tool": 2, "t2_material": "ASA"})
    del LOG[:]
    p, afc, api, remap, b = setup(pre=stale)
    check("restart: AFC said lane1, INDX has T2 loaded on the head: lane3 is AFC's now and synced",
          afc.ext.lane_loaded == "lane3" and synced(afc) == ["lane3"], (afc.ext.lane_loaded, synced(afc)))

    # ---- tool changes ----
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    g.cmd("T2")
    check("AFC's T2 -> INDX's change to T2; AFC's own CHANGE_TOOL never runs",
          "run _INDX_CHANGE_TOOL TOOL=2 KEEP_F=1" in LOG and "AFC CHANGE_TOOL ran" not in LOG and sv["active_tool"] == 2, LOG)
    del LOG[:]
    g.cmd("CHANGE_TOOL TOOL=1")
    check("INDX's CHANGE_TOOL TOOL=1 still works (AFC owns the name)", sv["active_tool"] == 1, LOG)
    check("CHANGE_TOOL TOOL=1 asks INDX to put the print's feedrate back after the change (KEEP_F=1, beta.11)",
          "run _INDX_CHANGE_TOOL TOOL=1 KEEP_F=1" in LOG, LOG)
    del LOG[:]
    g.cmd("CHANGE_TOOL TOOL=2 KEEP_F=0")
    check("CHANGE_TOOL ... KEEP_F=0: INDX's own KEEP_F=1 comes last and wins, as in INDX's CHANGE_TOOL",
          "run _INDX_CHANGE_TOOL TOOL=2 KEEP_F=0 KEEP_F=1" in LOG, LOG)
    g.cmd("CHANGE_TOOL LANE=lane4")
    check("AFC's CHANGE_TOOL LANE=lane4 -> T3", sv["active_tool"] == 3, LOG)
    del LOG[:]
    g.locked += 1
    afc.CHANGE_TOOL(afc.lanes["lane1"], new_extruder_temp=230, **afc_kw(g))
    g.locked -= 1
    check("AFC's change with a temperature passes TEMP=", "run _INDX_CHANGE_TOOL TOOL=0 TEMP=230 KEEP_F=1" in LOG, LOG)

    # ---- M104 / M109 ----
    del LOG[:]
    g.cmd("M104 S220 T1")
    g.cmd("M109 S200")
    check("M104 T1 S220 -> INDX_SET_TEMP with the slicer's T (INDX maps it)",
          "run INDX_SET_TEMP TARGET=220 WAIT=0 SRC=M104 TOOL=1" in LOG, LOG)
    check("M109 S200 -> INDX_SET_TEMP WAIT=1", "run INDX_SET_TEMP TARGET=200 WAIT=1 SRC=M109" in LOG, LOG)
    check("AFC's M104 never heats", not any("heats the shared extruder" in l for l in LOG), LOG)

    # nozzle rating (INDX_SET_TEMP does not check it): 300 C unless INDX says otherwise
    del LOG[:]
    try:
        g.cmd("M104 S310")
        emsg = None
    except GError as e:
        emsg = str(e)
    check("M104 S310, not printing: refused with an error, nothing heated (INDX's default rating 300 C)",
          emsg is not None and "300 C" in emsg and not any("INDX_SET_TEMP" in l for l in LOG), (emsg, LOG))
    del LOG[:]
    g.cmd("M104 S300")
    check("M104 S300: at the rating, passed on", "run INDX_SET_TEMP TARGET=300 WAIT=0 SRC=M104" in LOG, LOG)
    api.extra["nozzle_max_temp"] = 280.0
    del LOG[:]
    p.objects["print_stats"].state = "printing"
    g.cmd("M109 S290 T0")
    check("M109 S290 in a print, INDX rating 280 C: no error, nothing heated, the print pauses",
          not any("INDX_SET_TEMP" in l for l in LOG) and "INDX PAUSE" in LOG, LOG)
    p.objects["print_stats"].state = "standby"
    api.extra.clear()
    del LOG[:]
    g.cmd("M104 S0")
    check("M104 S0 always passes", "run INDX_SET_TEMP TARGET=0 WAIT=0 SRC=M104" in LOG, LOG)

    # ---- PAUSE / RESUME ----
    del LOG[:]
    p.objects["print_stats"].state = "printing"
    g.cmd("PAUSE")
    check("PAUSE: INDX's runs, AFC's z hop does not", "INDX PAUSE" in LOG and not any("AFC PAUSE moves" in l for l in LOG), LOG)
    afc.in_toolchange = True
    g.cmd("RESUME")
    check("RESUME: INDX's runs, AFC's position restore does not; AFC's failure state is cleared",
          "INDX RESUME" in LOG and not any("AFC RESUME moves" in l for l in LOG) and afc.error.reset == 1 and not afc.in_toolchange, LOG)

    # ---- the lane follows INDX's feed even if Klipper unsynced it behind AFC's back ----
    p, afc, api, remap, b = setup()
    indx = p.indx
    indx.drop_sync_before_feed = True
    del LOG[:]
    p.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=ABS")
    check("lane unsynced in Klipper while AFC still has it synced: synced again before INDX's feed, and it follows",
          "feed T0 following=lane1" in LOG and any("lane1 follows T0's load" in l for l in LOG), LOG)
    indx.drop_sync_before_feed = False
    # a lane motor switched off behind the bridge's back (AFC does after its own moves)
    p, afc, api, remap, b = setup()
    l1 = afc.lanes["lane1"]
    l1.enabled = False
    g = p.gcode
    g.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=ABS")
    check("after a bridge load the lane that follows has its motor on", l1.enabled is True and "feed T0 following=lane1" in LOG, (l1.enabled, LOG))
    # AFC DEV keeps map as a list: no false "set map" warning
    p, afc, api, remap, b = setup(pre=lambda p, afc: [setattr(l, "map", ("T%d" % i,)) for i, l in enumerate(afc.lanes.values())])
    check("AFC DEV's list map (('T0',)): no false 'set map' warning", not any("set map" in w for w in b.warnings), b.warnings)

    # ---- a lane pushed to its tool but not loaded is remembered across a restart ----
    p, afc, api, remap, b = setup()
    indx = p.indx
    def fail_feed(g):
        LOG.append("feed failed")
        raise GError("INDX: filament load was not detected after 124.9 mm (0.0 J load energy)")
    p.gcode.ready_gcode_handlers["INDX_LOAD_FILAMENT"] = fail_feed
    try:
        p.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=ABS")
    except GError:
        pass
    sv = dict(p.objects["save_variables"].allVariables)
    check("a failed load: the lane stays marked as pushed to T0, also in save_variables",
          0 in b.rammed and sv.get("indx_bridge_rammed") == [0], (b.rammed, sv.get("indx_bridge_rammed")))
    # restart: a new bridge with the same saved variables
    p2, afc2, api2, remap2, b2 = setup(pre=lambda p, afc: p.objects["save_variables"].allVariables.update(sv))
    del LOG[:]
    p2.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=ABS")
    check("after a restart the retry does not push the lane again (no blind move into filament at the tool), it feeds",
          not any(l.startswith("ram lane1") for l in LOG) and "feed T0 following=lane1" in LOG
          and p2.objects["save_variables"].allVariables.get("indx_bridge_rammed") == [], LOG)

    # ---- moving from indx-afc (before 0.3.0): settings and the pushed lane carried over ----
    sets = []
    def old_install(p, afc):
        p.objects["save_variables"].allVariables.update({
            "indx_settings": {"_INDX_AFC.ram_relief": 1.5, "_INDX_AFC.print_check": "stop", "TOOL_POSITIONS.z_hop": 0.4},
            "indx_afc_rammed": [2]})
        p.gcode.register_command("SET_GCODE_VARIABLE", lambda g: sets.append((g.get("MACRO"), g.get("VARIABLE"), g.get("VALUE"))))
    p, afc, api, remap, b = setup(pre=old_install)
    st = p.objects["save_variables"].allVariables["indx_settings"]
    check("indx-afc's saved settings move to _INDX_BRIDGE, the old keys go, INDX's own stay",
          st == {"_INDX_BRIDGE.ram_relief": 1.5, "_INDX_BRIDGE.print_check": "stop", "TOOL_POSITIONS.z_hop": 0.4}, st)
    check("and are applied now too", ("_INDX_BRIDGE", "ram_relief", "1.5") in sets and ("_INDX_BRIDGE", "print_check", '"stop"') in sets, sets)
    check("indx-afc's pushed lane (indx_afc_rammed) is still known after the rename", b.rammed == {2}, b.rammed)

    # ---- INDX_BRIDGE_CALIBRATE: the lane's path to its tool's gears ----
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    for n in afc.lanes.values():
        n.path = 2000.0
    l1 = afc.lanes["lane1"]
    del LOG[:]
    g.cmd("INDX_BRIDGE_CALIBRATE LANE=lane1")
    # fast pass stops at 2006 + 3; back off 20; slow pass from 1989 to 2006 + 0.2
    check("calibrate lane1 (path 2000 mm, 6 mm to close advance): measured 2006.2, dist_hub saved 35 mm shorter (overshoot 50 - 15): 1971.2",
          abs(l1.dist_hub - 1971.2) < 0.01 and "config_rewrite [AFC_stepper lane1] dist_hub: 1971.2" in LOG, (l1.dist_hub, LOG))
    check("calibrate: the empty T0 picked up first, the lane unsynced the whole time",
          sv["active_tool"] == 0 and all("kl_synced=False" in l for l in LOG if l.startswith("lane_")), LOG)
    check("calibrate: the lane ends back at its load sensor, nothing rammed",
          l1.tip == 0.0 and 0 not in b.rammed and synced(afc) == [], (l1.tip, b.rammed, synced(afc)))
    check("calibrate: the result is reported", any("2006.2 mm measured (fast pass 2009.0, back 20, slow pass 17.2)" in l and "saved" in l for l in LOG), LOG)
    del LOG[:]
    g.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
    check("the next load rams with the calibrated dist_hub; its blind part stops short of the gears",
          any(l.startswith("ram lane1 1971") for l in LOG) and l1.blind_past_gears == 0.0 and "say INDX Bridge: lane1 loaded into T0" in LOG, (LOG, l1.blind_past_gears))
    # with 50 mm of compression before the switch closes, the blind part still stops short
    for comp, name in ((50.0, "lane3"),):
        lc = afc.lanes[name]
        lc.comp = comp
        g.cmd("INDX_BRIDGE_CALIBRATE LANE=%s" % name)
        g.cmd("INDX_BRIDGE_LOAD LANE=%s TYPE=PLA" % name)
        check("50 mm of compression before the switch closes: the calibrated ram's blind part still stops short of the gears, and it homes",
              lc.blind_past_gears == 0.0 and "say INDX Bridge: lane3 loaded into T2" in LOG, (lc.dist_hub, lc.blind_past_gears, LOG[-3:]))
    # why not longer: AFC rams dist_hub - 20 mm without watching the buffer
    l2x = afc.lanes["lane2"]
    l2x.dist_hub = 2100.0
    g.cmd("INDX_BRIDGE_LOAD LANE=lane2 TYPE=PLA")
    check("(model check) a dist_hub 100 mm too long drives the filament 80 mm past the gears before AFC homes",
          abs(l2x.blind_past_gears - 80.0) < 0.01, l2x.blind_past_gears)

    p, afc, api, remap, b = setup()
    for n in afc.lanes.values():
        n.path = 1500.0
    l2 = afc.lanes["lane2"]
    g = p.gcode
    g.cmd("INDX_BRIDGE_CALIBRATE LANE=lane2 SAVE=0")
    check("SAVE=0: measured and reported, dist_hub unchanged, nothing saved",
          l2.dist_hub == 900.0 and not any(l.startswith("config_rewrite") for l in LOG)
          and any("1506.2 mm measured" in l and "not saved" in l for l in LOG), (l2.dist_hub, LOG))
    check("SAVE=0: the lane back at its load sensor", l2.tip == 0.0, l2.tip)
    try:
        g.cmd("INDX_BRIDGE_CALIBRATE LANE=lane2 MAX=1000")
        emsg = None
    except GError as e:
        emsg = str(e)
    check("path longer than MAX=1000: an error, the lane back at its load sensor, dist_hub unchanged",
          emsg is not None and "within 1000 mm" in emsg and l2.tip == 0.0 and l2.dist_hub == 900.0, (emsg, l2.tip, l2.dist_hub))

    l2.homing_fails = True
    del LOG[:]
    try:
        g.cmd("INDX_BRIDGE_CALIBRATE LANE=lane2")
        emsg = None
    except GError as e:
        emsg = str(e)
    check("AFC's homing move fails: stops with the reason and what to do, no second homing move, dist_hub unchanged, lane motor off",
          emsg is not None and "AFC.log" in emsg and "LANE_UNLOAD LANE=lane2" in emsg
          and len([l for l in LOG if l.startswith("lane_move")]) == 1 and l2.dist_hub == 900.0 and not l2.enabled, (emsg, LOG))
    check("calibration homes at AFC's calibration speed, not its long-move speed",
          l2.speeds[-1] == SpeedMode.CALIBRATION, l2.speeds)
    l2.homing_fails = False

    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    for n in afc.lanes.values():
        n.path = 1200.0
    sv["t1_material"] = "PLA"
    afc.lanes["lane3"].adv_at_rest = True
    del LOG[:]
    try:
        g.cmd("INDX_BRIDGE_CALIBRATE LANE=lane2")
        emsg = None
    except GError as e:
        emsg = str(e)
    check("calibrate a tool that has filament: refused, nothing moved",
          emsg is not None and "unload" in emsg.lower() and not any(l.startswith("lane_") for l in LOG), (emsg, LOG))
    try:
        g.cmd("INDX_BRIDGE_CALIBRATE LANE=lane3")
        emsg = None
    except GError as e:
        emsg = str(e)
    check("calibrate with the advance switch closed at rest: refused before any move",
          emsg is not None and "advance switch closed" in emsg and not any(l.startswith("lane_") for l in LOG), (emsg, LOG))
    # the same on a load: a buffer left compressed (the user's printer, after
    # a snag) made AFC's homing "reach" the gears at 0 mm
    del LOG[:]
    try:
        g.cmd("INDX_BRIDGE_LOAD LANE=lane3 TYPE=PLA")
        emsg = None
    except GError as e:
        emsg = str(e)
    check("load with the advance switch closed before the push: refused, nothing moved, no pickup",
          emsg is not None and "advance switch closed before the push" in emsg
          and not any(l.startswith("lane_") or l.startswith("ram ") or "INDX_CHANGE_TOOL" in l for l in LOG), (emsg, LOG))
    afc.lanes["lane3"].adv_at_rest = False
    afc.lanes["lane4"].load_state = False
    del LOG[:]
    g.cmd("INDX_BRIDGE_CALIBRATE LANE=ALL")
    check("LANE=ALL: calibrates the empty tools with filament, skips T1 (filament) and lane4 (no filament)",
          sorted(l for l in LOG if l.startswith("config_rewrite")) == ["config_rewrite [AFC_stepper lane1] dist_hub: 1171.2",
                                                                         "config_rewrite [AFC_stepper lane3] dist_hub: 1171.2"]
          and any("not calibrating lane2" in l and "lane4" in l for l in LOG), LOG)
    p.objects["print_stats"].state = "printing"
    try:
        g.cmd("INDX_BRIDGE_CALIBRATE LANE=lane1")
        emsg = None
    except GError as e:
        emsg = str(e)
    check("calibrate during a print: refused", emsg is not None and "during a print" in emsg, emsg)
    p.objects["print_stats"].state = "standby"

    # ---- a lane feeding a tool without a hotend ----
    def no_heat(p, afc):
        p.objects["indx_api"].extra["no_heat_tools"] = [2]
    try:
        setup(pre=no_heat)
        emsg = None
    except Exception as e:
        emsg = str(e)
    check("start: a lane feeding a tool in INDX's no_heat_tools is a config error naming the lane and the tool",
          emsg is not None and "lane3" in emsg and "T2" in emsg and "no_heat_tools" in emsg, emsg)

    # ---- load ----
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    p.objects["gcode_macro _INDX_BRIDGE"].variables["ram_relief"] = 1.5
    sv.update({"t0_material": "PLA"})
    g.cmd("_INDX_CHANGE_TOOL TOOL=0")
    del LOG[:]
    g.cmd("INDX_BRIDGE_LOAD LANE=lane2")
    order = [l for l in LOG if l.startswith(("run INDX_CHANGE_TOOL", "ram ", "lane_adv", "feed ", "run LOAD_FILAMENT"))]
    check("load: LOAD_FILAMENT with AFC's material and color; pick up, ram with nothing synced, relief, then the feed with the lane following",
          order == ["run LOAD_FILAMENT TOOL=1 TYPE=PLA COLOR=ff0000", "run INDX_CHANGE_TOOL TOOL=1 RETURN=none",
                    "ram lane2 900 buffer kl_synced=False", "lane_adv lane2 -1.500 kl_synced=False", "feed T1 following=lane2"], order)
    check("load: lane2 synced after, lane1 not", synced(afc) == ["lane2"], synced(afc))
    check("load: no waiting on the G-code lock", no_deadlock())

    del LOG[:]
    g.cmd("LOAD_FILAMENT TOOL=2 TYPE=PETG")
    order = [l for l in LOG if l.startswith(("ram ", "feed "))]
    check("INDX's own LOAD_FILAMENT (its page, INDX_LOAD, INDX_LOAD_ALL): the lane rams and follows too",
          order == ["ram lane3 900 buffer kl_synced=False", "feed T2 following=lane3"] and sv["t2_material"] == "PETG", order)
    del LOG[:]
    g.cmd("LOAD_FILAMENT TOOL=2 TYPE=PETG")
    check("LOAD_FILAMENT on a loaded tool (a reload): no second ram, the lane follows",
          not any(l.startswith("ram ") for l in LOG) and "feed T2 following=lane3" in LOG, LOG)
    afc.lanes["lane4"].load_state = False
    del LOG[:]
    g.cmd("LOAD_FILAMENT TOOL=3 TYPE=PLA")
    check("LOAD_FILAMENT with no filament in the lane: INDX's load by hand, said so",
          not any(l.startswith("ram ") for l in LOG) and any("by hand" in l for l in LOG), LOG)

    p, afc, api, remap, b = setup(opts={"lanes": "lane1, -, lane3, lane4"})
    p.gcode.cmd("LOAD_FILAMENT TOOL=1 TYPE=PLA")
    check("a dock no lane feeds loads as plain INDX", "feed T1 following=none" in LOG and not any(l.startswith("ram") for l in LOG), LOG)

    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    sv["t1_material"] = "PETG"
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD TOOL=1"))
    check("load: refused when INDX has filament in the tool", r and "already has filament" in r, r)
    afc.lanes["lane3"].load_state = False
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD TOOL=2"))
    check("load: refused with no filament at the lane's load sensor", r and "load sensor" in r, r)
    afc.lanes["lane4"].unit_obj.ram_ok = False
    del LOG[:]
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD TOOL=3"))
    check("load: AFC's homing move fails in the ram: stops before any feed, nothing left synced, no second homing move",
          r and "homing move" in r and "failed" in r and not any(l.startswith("feed") for l in LOG) and synced(afc) == []
          and not any(l.startswith("lane_move lane4 -") for l in LOG), (r, LOG))
    afc.lanes["lane4"].unit_obj.ram_ok = True
    # a snag: the filament stops short of the gears, the buffer never sees
    # the ram (the user's printer, a tip caught at the tool's inlet)
    snag = afc.lanes["lane4"]
    snag.path, snag.tip, snag.rammed = 5000.0, 0.0, False
    del LOG[:]
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD TOOL=3"))
    check("load: a ram that never reaches the gears stops before any feed, nothing left synced",
          r and "did not reach" in r and not any(l.startswith("feed") for l in LOG) and synced(afc) == [], (r, LOG))
    check("load: ... and the lane is pulled back to its load sensor, not left down the tube",
          "back at its load sensor" in (r or "") and snag.tip == 0.0
          and any(l.startswith("lane_move lane4 -") and " load " in l for l in LOG), (r, snag.tip, LOG))
    # the snag cleared: a path the ram reaches (dist_hub 900 - 20 blind, then up to 70 homing)
    snag.path = 900.0
    del LOG[:]
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD TOOL=3"))
    check("load: ... and loads again from there once the path is clear", r is None and any(l.startswith("ram lane4") for l in LOG)
          and any("LOAD_FILAMENT" in l and "TOOL=3" in l for l in LOG), (r, LOG))
    snag.path, snag.tip = None, 0.0

    # ---- a lane that does not get home (0.3.12 said it had) ----
    p2, afc2, _, _, b2 = setup()
    g2, sv2, far = p2.gcode, p2.objects["save_variables"].allVariables, afc2.lanes["lane1"]
    far.path, far.tip = 940.0, 0.0
    g2.cmd("INDX_BRIDGE_LOAD TOOL=0")
    far.tip = 2500.0                       # further than two goes home reach
    r = err(lambda: g2.cmd("INDX_BRIDGE_UNLOAD TOOL=0"))
    check("unload: the load sensor never opens (AFC: homed False, no error): an error, the lane remembered, its motor off",
          r and "did not get back to its load sensor" in r and b2.lost == {0} and sv2.get("indx_bridge_lost") == [0] and not far.enabled, (r, b2.lost))
    far.tip, far.blind_past_gears = 600.0, 0.0
    r = err(lambda: g2.cmd("INDX_BRIDGE_LOAD TOOL=0"))
    check("... the next load brings it home before it pushes: nothing goes past the gears unwatched",
          r is None and far.blind_past_gears == 0.0 and b2.lost == set() and sv2.get("indx_bridge_lost") == [], (r, far.blind_past_gears, b2.lost))

    # ---- the buffer's switch reported after the homing trigger (AFC 1.3.5's fix) ----
    def late(lane, reads):
        real, n = lane.get_toolhead_pre_sensor_state, [0]

        def state():
            if real() and n[0] < reads:
                n[0] += 1
                return False
            return real()
        lane.get_toolhead_pre_sensor_state = state
    for reads, what in ((1, "one late reading: waits"), (3, "still open after the wait: nudges on, as AFC")):
        p2, afc2, _, _, b2 = setup()
        lane2 = afc2.lanes["lane1"]
        lane2.path, lane2.tip = 940.0, 0.0
        late(lane2, reads)
        del LOG[:]
        r = err(lambda: p2.gcode.cmd("INDX_BRIDGE_LOAD TOOL=0"))
        nudges = [l for l in LOG if l.startswith("lane_adv lane1 5.000")]
        check("load: " + what, r is None and len(nudges) == reads - 1, (r, nudges))

    # ---- spool ids ----
    def with_spools(p, afc):
        sv = p.objects["save_variables"].allVariables
        p.objects["gcode_macro INDX_SET_SPOOL"] = Macro()

        def set_spool(c):
            LOG.append("INDX has spool %d for T%d" % (c.get_int("ID"), c.get_int("TOOL")))
            sv["t%d_spool" % c.get_int("TOOL")] = c.get_int("ID")
        p.gcode.register_command("INDX_SET_SPOOL", set_spool)
        sv["t3_spool"] = 99                # typed on the INDX page; lane4 has none in AFC
        for n, sid in (("lane1", 12), ("lane2", "34"), ("lane3", ""), ("lane4", None)):
            afc.lanes[n].spool_id = sid
    p2, afc2, _, _, b2 = setup(pre=with_spools)
    g2, sv2 = p2.gcode, p2.objects["save_variables"].allVariables
    ids = lambda: [sv2.get("t%d_spool" % d) for d in range(4)]
    check("spools: AFC's ids are in INDX after the start; no id in AFC leaves one typed in INDX alone", ids() == [12, 34, None, 99], ids())
    del LOG[:]
    g2.cmd("INDX_BRIDGE_SYNC")
    check("spools: nothing written when nothing changed", not any("INDX has spool" in l or "indx_bridge_spools" in l for l in LOG), LOG)
    afc2.lanes["lane1"].spool_id, afc2.lanes["lane2"].spool_id = 56, None
    p2.objects["print_stats"].state = "printing"
    plan = g2.register_command("INDX_REMAP_PLAN", None)
    seen = []
    g2.register_command("INDX_REMAP_PLAN", lambda c: (seen.append(ids()), plan(c)))
    g2.cmd("INDX_BRIDGE_SYNC")             # wraps the new INDX_REMAP_PLAN too
    afc2.lanes["lane3"].spool_id = 78
    g2.cmd("INDX_PRINT_START TOOLS=0,1")
    check("spools: a spool changed or taken out since is right before INDX's print start reads the ids", seen == [[56, 0, 78, 99]], seen)
    p2.objects["print_stats"].state = "standby"
    p2.objects["gcode_macro _INDX_BRIDGE"].variables["spool_ids"] = False
    afc2.lanes["lane1"].spool_id = 57
    g2.cmd("INDX_BRIDGE_SYNC")
    check("spools: off in the settings, INDX's ids are left alone", ids()[0] == 56, ids())

    afc.lanes["lane1"].material = "Silk Rainbow"
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD TOOL=0"))
    check("load: an unknown material asks for TYPE=", r and "TYPE=" in r, r)
    p.objects["gcode_macro _INDX_BRIDGE"].variables["load_type"] = "PETG"
    del LOG[:]
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD TOOL=0"))
    check("load: the Load material setting does not replace a material INDX has no preset for (0.3.14 loaded it as PETG)",
          r and "SILK RAINBOW" in r and "TYPE=" in r and not any(l.startswith(("run LOAD_FILAMENT", "ram ")) for l in LOG), (r, LOG))
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD_ALL"))
    check("load all: the same, before any lane moves", r and "SILK RAINBOW" in r and not any(l.startswith("ram ") for l in LOG), (r, LOG))
    afc.lanes["lane1"].material = None
    g.cmd("INDX_BRIDGE_LOAD TOOL=0")
    check("load: the Load material setting fills in for a lane with no material", any(l.startswith("run LOAD_FILAMENT TOOL=0 TYPE=PETG") for l in LOG), LOG)
    mat = lambda m: b._material(types.SimpleNamespace(material=m, name="lane1"), "")
    check("load: AFC's PETG-CF is INDX's PETG preset; PA-CF is PA; PLA+ and Silk PLA are PLA; none at all is the setting's",
          [mat(m) for m in ("PETG-CF", "PA-CF", "PLA+", "Silk PLA", "Rapid PETG", "", "None")] == ["PETG", "PA", "PLA", "PLA", "PETG", "PETG", "PETG"])
    check("load: PCTG is not PC, and not the setting's either", "PCTG" in (err(lambda: mat("PCTG")) or ""))
    p.objects["print_stats"].state = "printing"
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD TOOL=3 TYPE=PLA"))
    check("load: refused while printing", r and "while printing" in r, r)
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD_ALL"))
    check("load all: refused during a print", r and "during a print" in r, r)

    # ---- beta.15: INDX's own loads call _INDX_FIL_LOAD, LOAD_FILAMENT is an alias ----
    def beta15(p, afc):
        g, indx = p.gcode, p.indx
        load = g.register_command("LOAD_FILAMENT", None)          # INDX's load, now under its inner name
        g.register_command("_INDX_FIL_LOAD", load)
        g.register_command("LOAD_FILAMENT", lambda c: g.run_script_from_command(
            ("_INDX_FIL_LOAD " + c.get_raw_command_parameters()).strip()))
        g.register_command("INDX_LOAD", lambda c: g.run_script_from_command(
            ("_INDX_FIL_LOAD " + c.get_raw_command_parameters()).strip()))
    p, afc, api, remap, b = setup(pre=beta15)
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    g.cmd("INDX_LOAD TOOL=1 TYPE=PLA")
    rams = [l for l in LOG if l.startswith(("ram ", "feed "))]
    check("beta.15: INDX_LOAD (the page's Load, via _INDX_FIL_LOAD): the lane rams and follows",
          rams == ["ram lane2 900 buffer kl_synced=False", "feed T1 following=lane2"] and sv.get("t1_material") == "PLA", rams)
    del LOG[:]
    g.cmd("LOAD_FILAMENT TOOL=2 TYPE=PETG")
    rams = [l for l in LOG if l.startswith(("ram ", "feed "))]
    check("beta.15: LOAD_FILAMENT (alias of _INDX_FIL_LOAD): one ram, not two", rams == ["ram lane3 900 buffer kl_synced=False", "feed T2 following=lane3"], rams)
    del LOG[:]
    g.cmd("INDX_BRIDGE_LOAD LANE=lane4")
    rams = [l for l in LOG if l.startswith(("ram ", "feed "))]
    check("beta.15: INDX_BRIDGE_LOAD: one ram, the lane follows", rams == ["ram lane4 900 buffer kl_synced=False", "feed T3 following=lane4"], rams)
    check("beta.15: no 'has no command to wrap' warning, and the wrap reported as in place",
          not any("to wrap" in w for w in b.warnings) and "_INDX_FIL_LOAD" not in b._commands_state(), (b.warnings, b._commands_state()))
    # beta.15's INDX_LOAD (Filament is in) and INDX_LOAD_ALL: INDX picks the
    # tool up and goes to the purge spot itself, then _INDX_FIL_LOAD SPOT=0:
    # the bridge must not pick up again (the head would leave the spot)
    def beta15_spot(p, afc):
        beta15(p, afc)
        g = p.gcode
        def load_pushed(c):
            t = c.get_int("TOOL")
            g.run_script_from_command("_INDX_CHANGE_TOOL TOOL=%d" % t)
            LOG.append("spot T%d" % t)
            g.run_script_from_command("_INDX_FIL_LOAD TOOL=%d TYPE=PLA SPOT=0" % t)
        g.register_command("INDX_LOAD", None)
        g.register_command("INDX_LOAD", load_pushed)
    p, afc, api, remap, b = setup(pre=beta15_spot)
    g = p.gcode
    del LOG[:]
    g.cmd("INDX_LOAD TOOL=2")
    seq = [l for l in LOG if l.startswith(("spot", "ram ", "feed ", "run INDX_CHANGE_TOOL"))]
    check("beta.15: INDX at its purge spot first: the ram follows without a second pickup, the head stays",
          seq == ["spot T2", "ram lane3 900 buffer kl_synced=False", "feed T2 following=lane3"], seq)
    p, afc, api, remap, b = setup()
    check("before beta.15 (no _INDX_FIL_LOAD): no warning about it", not any("_INDX_FIL_LOAD" in w for w in b.warnings), b.warnings)

    # ---- open beta (updates 1 to 6, December 2026) ----
    def open_beta(p, afc):
        """INDX's load: HOME=all (a full G28 once the load starts, if needed), a
        load into a loaded tool refused without RELOAD=1, INDX_STOP."""
        beta15(p, afc)
        g, th, sv = p.gcode, p.objects["toolhead"], p.objects["save_variables"].allVariables
        p.objects["indx_load_stop"] = object()
        p.stop_asked = False

        def g28(c):
            act = sv.get("active_tool", -1)
            p.indx.change(0)                      # the reference tool homes Z
            th.homed = "xyz"
            LOG.append("homed with T0 (T%s was on the head)" % act)
        g.register_command("G28", g28)

        def stop(c):
            if c.get_int("CHECK", 0) and p.stop_asked:
                p.stop_asked = False
                raise GError("LOAD_FILAMENT: stopped by INDX_STOP after the pickup")
        g.register_command("_INDX_LOAD_STOP", stop)
        inner = g.register_command("_INDX_FIL_LOAD", None)

        def load(c):
            t = c.get_int("TOOL")
            if sv.get("t%d_material" % t) not in (None, "", "NONE") and not c.get_int("RELOAD", 0):
                raise GError("LOAD_FILAMENT: a load is for an empty tool. Nothing moved.")
            if th.homed != "xyz":
                g.run_script_from_command("G28")
            inner(c)
        g.register_command("_INDX_FIL_LOAD", load)
        # filament_state only on a change (indx_api.py), none for a tool
        # that was recorded empty already
        ev = p.indx.ev
        seen = {}

        def filtered(e, **kw):
            if e == "filament_state":
                if seen.get(kw["tool"], 0) == kw["loaded"]:
                    return
                seen[kw["tool"]] = kw["loaded"]
            ev(e, **kw)
        p.indx.ev = filtered

    for how in ("INDX_BRIDGE_LOAD LANE=lane3", "LOAD_FILAMENT TOOL=2 TYPE=PLA"):
        p, afc, api, remap, b = setup(pre=open_beta)
        p.objects["toolhead"].homed = "xy"
        del LOG[:]
        r = err(lambda: p.gcode.cmd(how))
        seq = [l for l in LOG if l.startswith(("homed", "ram ", "feed "))]
        check("open beta: %s with Z not homed homes before the ram, never with the filament at the gears" % how.split()[0],
              r is None and len(seq) == 3 and seq[0].startswith("homed") and seq[1].startswith("ram lane3")
              and seq[2] == "feed T2 following=lane3", (r, seq))
    p, afc, api, remap, b = setup(pre=open_beta)
    p.objects["save_variables"].allVariables["t2_material"] = "PLA"
    del LOG[:]
    r = err(lambda: p.gcode.cmd("LOAD_FILAMENT TOOL=2 TYPE=PLA RAM=1"))
    check("open beta: RAM=1 into a tool recorded loaded: INDX refuses before the lane pushes",
          r and "empty tool" in r and not any(l.startswith("ram ") for l in LOG), (r, LOG))
    r = err(lambda: p.gcode.cmd("LOAD_FILAMENT TOOL=2 TYPE=PLA RAM=1 RELOAD=1"))
    check("open beta: ... and RELOAD=1 rams and loads", r is None and any(l.startswith("ram lane3") for l in LOG), (r, LOG))
    # INDX_STOP while the lane rams
    p, afc, api, remap, b = setup(pre=open_beta)
    unit = afc.lanes["lane3"].unit_obj
    orig_ram = unit._load_then_home

    def ram_and_stop(*a, **kw):
        p.stop_asked = True
        return orig_ram(*a, **kw)
    unit._load_then_home = ram_and_stop
    r = err(lambda: p.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane3"))
    check("open beta: INDX_STOP during the ram ends the load before it feeds, the lane marked as pushed, nothing synced",
          r and "INDX_STOP" in r and not any(l.startswith("feed") for l in LOG) and 2 in b.rammed and not b.fed and synced(afc) == [], (r, LOG))
    # INDX_STOP in the feed: the filament is in the gears, INDX records the tool empty
    def stopped_load():
        p, afc, api, remap, b = setup(pre=open_beta)
        p.objects["toolhead"].ext.get_heater = lambda: types.SimpleNamespace(get_status=lambda t: {"target": 245.0})
        feed = p.gcode.ready_gcode_handlers["INDX_LOAD_FILAMENT"]
        real = b.prev["INDX_LOAD_FILAMENT"]

        def cut(c):
            raise GError("LOAD_FILAMENT: stopped by INDX_STOP in the feed")
        p.gcode.ready_gcode_handlers["INDX_LOAD_FILAMENT"] = lambda c: b._with_ctx(c, b._cmd_indx_load_filament, c, cut)
        r = err(lambda: p.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane3"))
        p.gcode.ready_gcode_handlers["INDX_LOAD_FILAMENT"] = feed
        p.reactor.run()
        del LOG[:]
        return p, afc, b, r

    def order(*starts):
        at = [next((i for i, l in enumerate(LOG) if l.startswith(s)), None) for s in starts]
        return None not in at and at == sorted(at)
    p, afc, b, r = stopped_load()
    sv = p.objects["save_variables"].allVariables
    check("open beta: a load stopped in its feed is remembered, with its temperature, also in save_variables",
          r and "INDX_STOP" in r and b.fed == {2: 245.0} and sv.get("indx_bridge_fed") == {2: 245.0}, (r, b.fed, sv))
    r = err(lambda: p.gcode.cmd("INDX_BRIDGE_UNLOAD LANE=lane3"))
    check("open beta: ... INDX_BRIDGE_UNLOAD takes the filament out of the gears hot before the lane pulls it home",
          r is None and any(l.startswith("run INDX_UNLOAD TOOL=2 CONFIRM=1 TEMP=245") for l in LOG)
          and order("run _INDX_UNLOAD_PULL", "lane_move lane3 -900") and b.fed == {} and 2 not in b.rammed, (r, LOG))
    p.reactor.run()
    check("open beta: ... once: the lane goes home one time", sum(l.startswith("lane_move lane3 -900") for l in LOG) == 1, LOG)
    p, afc, b, r = stopped_load()
    r = err(lambda: p.gcode.cmd("INDX_UNLOAD TOOL=2 CONFIRM=1"))
    p.reactor.run()
    check("open beta: ... INDX_UNLOAD (what INDX says to do next): the lane goes home, and the next load rams again",
          r is None and sum(l.startswith("lane_move lane3 -900") for l in LOG) == 1 and 2 not in b.rammed and no_deadlock(), (r, b.rammed, LOG))
    afc.lanes["lane3"].rammed = False      # the buffer, free again with the lane back home
    del LOG[:]
    r = err(lambda: p.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane3"))
    check("open beta: ... and it loads", r is None and any(l.startswith("ram lane3") for l in LOG) and "feed T2 following=lane3" in LOG
          and b.fed == {}, (r, LOG))
    p, afc, b, r = stopped_load()
    del LOG[:]
    r = err(lambda: afc.LANE_UNLOAD(afc.lanes["lane3"], **({"gcmd": "callback"} if NEW_AFC else {})))
    check("open beta: ... AFC's Eject is refused while the gears may hold the filament", b.fed == {2: 245.0}
          and not any(l.startswith("AFC LANE_UNLOAD") for l in LOG), (r, LOG))
    saved = dict(p.objects["save_variables"].allVariables)
    p, afc, api, remap, b = setup(pre=lambda p, afc: (open_beta(p, afc), p.objects["save_variables"].allVariables.update(saved)))
    check("open beta: ... still known after a restart", b.fed == {2: 245.0}, b.fed)

    # ---- load all / unload all ----
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    sv.update({"t1_material": "PLA", "ref_tool": 0})
    afc.lanes["lane4"].load_state = False
    g.cmd("INDX_BRIDGE_LOAD_ALL")
    feeds = [l for l in LOG if l.startswith("feed")]
    check("load all: the lanes with filament and an empty tool, the reference tool last",
          feeds == ["feed T2 following=lane3", "feed T0 following=lane1"] and sv["active_tool"] == 0, feeds)
    p.objects["gcode_macro _INDX_BRIDGE"].variables["prime_test"] = True
    sv["t1_material"] = "NONE"
    del LOG[:]
    g.cmd("INDX_BRIDGE_LOAD TOOL=1")
    check("load: the prime test setting runs INDX_PRIME_TEST after",
          "run INDX_PRIME_TEST" in LOG and LOG.index("run INDX_PRIME_TEST") > LOG.index("feed T1 following=lane2"), LOG)
    del LOG[:]
    g.cmd("INDX_BRIDGE_UNLOAD_ALL")
    homes = [l for l in LOG if l.startswith("lane_move")]
    check("unload all: every loaded tool, each lane home", len(homes) == 3 and all(sv["t%d_material" % d] == "NONE" for d in (0, 1, 2)), homes)

    # ---- INDX's hints before a lane moves (API 1.2, beta.12.1: screen.actions) ----
    def hints(api, load_tools=None, unload_tools=None, load_why=None, minor=2):
        def act(why, tools):
            return {"allowed": why is None, "why": why, "per_tool": True,
                    "tools": {str(t): {"allowed": False, "why": w} for t, w in (tools or {}).items()}}
        api.extra = {"api_minor": minor, "screen": {"actions": {"load": act(load_why, load_tools), "unload": act(None, unload_tools)}}}

    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    hints(api, load_tools={1: "The T1 dock is not measured yet."})
    del LOG[:]
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD LANE=lane2 TYPE=PLA"))
    moved = [l for l in LOG if l.startswith(("ram ", "lane_", "run INDX_CHANGE_TOOL", "feed "))]
    check("load: INDX would refuse T1 (dock not measured): refused with INDX's reason, nothing moved",
          r and "dock is not measured" in r and not moved and sv.get("t1_material", "NONE") in ("NONE", None), (r, moved))
    r = err(lambda: g.cmd("LOAD_FILAMENT TOOL=1 TYPE=PLA"))
    moved = [l for l in LOG if l.startswith(("ram ", "lane_", "feed "))]
    check("LOAD_FILAMENT (INDX's page, a touch screen): the same check before the ram", r and "not measured" in r and not moved, (r, moved))
    hints(api, load_why="T3 may be half on the head: check the head first.")
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA"))
    check("load: INDX refuses every load (a tool may be half on the head): refused, nothing moved",
          r and "half on the head" in r and not [l for l in LOG if l.startswith("ram ")], r)
    hints(api, load_why="A tool change is running.")
    g.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
    check("load: 'A tool change is running' is not trusted from inside the bridge's own command (Klipper is busy with it)",
          "feed T0 following=lane1" in LOG, [l for l in LOG if l.startswith("feed")])
    # API 1.3 (beta.15): reasons carry a code; "changing" is skipped by code,
    # whatever its wording
    api.extra = {"api_minor": 3, "screen": {"actions": {"load": {"allowed": False, "code": "changing",
                 "why": "Reworded: a change runs.", "per_tool": True, "tools": {}}}}}
    del LOG[:]
    g.cmd("INDX_BRIDGE_LOAD LANE=lane2 TYPE=PLA")
    check("API 1.3: code 'changing' is skipped by its code, not its text", "feed T1 following=lane2" in LOG, LOG[-3:])
    api.extra = {"api_minor": 3, "screen": {"actions": {"load": {"allowed": True, "per_tool": True,
                 "tools": {"2": {"allowed": False, "code": "dock_unmeasured", "why": "The T2 dock is not measured yet."}}}}}}
    r = err(lambda: g.cmd("INDX_BRIDGE_LOAD LANE=lane3 TYPE=PLA"))
    check("API 1.3: another code still refuses, with INDX's reason", r and "not measured" in r, r)
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    hints(api, load_tools={1: "The T1 dock is not measured yet."}, minor=1)
    g.cmd("INDX_BRIDGE_LOAD LANE=lane2 TYPE=PLA")
    check("an INDX before api_minor 2: no hints read, the load runs as before", "feed T1 following=lane2" in LOG, LOG[-3:])

    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    sv.update({"ref_tool": 0})
    hints(api, load_tools={2: "T2 is a tool without heating."})
    del LOG[:]
    g.cmd("INDX_BRIDGE_LOAD_ALL TYPE=PLA")
    feeds = [l for l in LOG if l.startswith("feed")]
    check("load all: the tool INDX would refuse is left out and named, the others load",
          "feed T2 following=lane3" not in feeds and "feed T0 following=lane1" in feeds
          and any("not loading T2 (T2 is a tool without heating.)" in m for m in g.info), (feeds, g.info[-4:]))
    hints(api, unload_tools={1: "The T1 dock is not measured yet."})
    del LOG[:]
    g.cmd("INDX_BRIDGE_UNLOAD_ALL")
    check("unload all: the refused tool keeps its filament, its lane stays", sv["t1_material"] != "NONE" and sv["t0_material"] == "NONE",
          (sv["t0_material"], sv["t1_material"]))
    r = err(lambda: g.cmd("INDX_BRIDGE_UNLOAD LANE=lane2"))
    check("unload: INDX would refuse: refused with its reason, the lane stays", r and "not measured" in r and sv["t1_material"] != "NONE", r)

    # ---- unload ----
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    sv.update({"t2_material": "PLA"})
    g.cmd("INDX_BRIDGE_UNLOAD LANE=lane3")
    p.reactor.run()
    seq = [l for l in LOG if l.startswith(("tip ", "latch E", "lane_adv", "lane_move"))]
    latch = [l for l in seq if l.startswith("latch E")]
    adv = [l for l in seq if l.startswith("lane_adv")]
    check("unload: the tip shaping has the lane following", seq[0] == "tip T2 following=lane3", seq[:1])
    check("unload: the 65 mm pull runs in parts of 8 mm at most, the lane taking each back right after",
          len(latch) == 9 and len(adv) == 9 and all(seq[1 + 2 * i].startswith("latch E=-7.222") and seq[2 + 2 * i].startswith("lane_adv") for i in range(9))
          and abs(afc.lanes["lane3"].net + 65.0) < 0.01, seq)
    check("unload: the lane's own moves run unsynced", all("kl_synced=False" in l for l in adv), adv)
    check("unload: then the lane back to its load sensor, once", [l for l in seq if l.startswith("lane_move")] ==
          ["lane_move lane3 -900 load kl_synced=False"] and seq[-1].startswith("lane_move"), seq)
    check("unload: nothing synced after, AFC has no loaded lane", synced(afc) == [] and afc.ext.lane_loaded is None)
    check("unload: no waiting on the G-code lock", no_deadlock())

    # ---- INDX's cold pull on a lane-fed tool: the lane follows the pull ----
    def cold(p, afc):
        g, indx = p.gcode, p.indx
        def run(c):
            t = c.get_int("TOOL")
            indx.change(t)
            g.run_script_from_command("_TC_LATCH_MOVE E=5 F=300")          # a forward latch move: not a pull
            g.run_script_from_command("_TC_LATCH_MOVE E=-10 F=2400 I=99")  # break free
            g.run_script_from_command("_TC_LATCH_MOVE E=-65 F=900 I=99")   # out of the gears
            indx.sv["t%d_material" % t] = "NONE"
            indx.ev("filament_state", tool=t, loaded=0)
        g.register_command("_INDX_COLD_PULL_RUN", run)
    p, afc, api, remap, b = setup(pre=cold)
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    sv.update({"t1_material": "PLA"})
    del LOG[:]
    g.cmd("_INDX_COLD_PULL_RUN TOOL=1 HOT=220 PULL=90")
    p.reactor.run()
    seq = [l for l in LOG if l.startswith(("latch E", "lane_adv", "lane_move"))]
    latch = [l for l in seq if l.startswith("latch E")]
    check("cold pull: the forward latch move passes straight on", latch[0].startswith("latch E=5.000 "), latch[:1])
    check("cold pull: both pulls in parts of 8 mm at most, the lane following each (75 mm back)",
          len([l for l in latch if "E=-" in l]) == 2 + 9 and len([l for l in seq if l.startswith("lane_adv")]) == 11
          and abs(afc.lanes["lane2"].net + 75.0) < 0.01, seq)
    check("cold pull: the lane is not taken home (the plug stays in the tube)", not [l for l in seq if l.startswith("lane_move")], seq)
    check("cold pull: one message where the plug is", sum("followed the cold pull back 75 mm" in m for m in g.info) == 1, g.info[-3:])
    check("cold pull: nothing synced after, no waiting on the G-code lock", synced(afc) == [] and no_deadlock(), synced(afc))
    del LOG[:]
    g.cmd("_TC_LATCH_MOVE E=-10 F=900")
    check("a latch move outside a cold pull passes straight on", [l for l in LOG if l.startswith(("latch E", "lane_adv"))] == ["latch E=-10.000 following=none"], LOG)

    sv.update({"t0_material": "PLA"})
    del LOG[:]
    g.cmd("INDX_UNLOAD TOOL=0 CONFIRM=1")
    p.reactor.run()
    seq = [l for l in LOG if l.startswith(("latch E", "lane_adv", "lane_move"))]
    check("INDX's own unload (its page): the lane follows the pull and goes home after it, once",
          len([l for l in seq if l.startswith("lane_adv")]) == 9 and seq[-1] == "lane_move lane1 -900 load kl_synced=False"
          and LOG.count("lane_move lane1 -900 load kl_synced=False") == 1 and no_deadlock(), seq)
    p.objects["gcode_macro _INDX_BRIDGE"].variables["unload_chunk"] = 20.0
    sv.update({"t0_material": "PLA"})
    del LOG[:]
    g.cmd("INDX_BRIDGE_UNLOAD TOOL=0")
    check("unload: the Unload step setting changes the parts (20 mm: 4)", len([l for l in LOG if l.startswith("latch E")]) == 4, LOG)

    p, afc, api, remap, b = setup(opts={"lanes": "lane1, -, lane3, lane4"})
    p.objects["save_variables"].allVariables["t1_material"] = "PLA"
    p.gcode.cmd("INDX_UNLOAD TOOL=1 CONFIRM=1")
    check("a dock no lane feeds unloads as plain INDX (one 65 mm pull)", [l for l in LOG if l.startswith("latch E")] == ["latch E=-65.000 following=none"], LOG)

    p, afc, api, remap, b = setup()
    g = p.gcode
    p.objects["save_variables"].allVariables.update({"t0_material": "PLA"})
    g.locked += 1
    afc.LANE_UNLOAD(afc.lanes["lane1"], **afc_kw(g))
    check("eject: refused while the tool still has the filament", any("still has" in l for l in LOG) and "AFC LANE_UNLOAD lane1" not in LOG, LOG)
    afc.LANE_UNLOAD(afc.lanes["lane2"], **afc_kw(g))
    check("eject: an empty tool's lane ejects as AFC does", any(l.startswith("AFC LANE_UNLOAD lane2") for l in LOG), LOG)
    # AFC DEV's cmd_LANE_UNLOAD calls self.LANE_UNLOAD(cur_lane, gcmd), and
    # passes gcmd= (and load_to_gears=, restore_temp=) to the others
    del LOG[:]
    afc.LANE_UNLOAD(afc.lanes["lane2"], Gcmd(g, "LANE_UNLOAD LANE=lane2") if NEW_AFC else object())
    check("eject from AFC DEV (gcmd passed by position): no TypeError, gcmd handed on", "AFC LANE_UNLOAD lane2 gcmd" in LOG, LOG)
    for call in (lambda: afc.TOOL_LOAD(afc.lanes["lane9"] if "lane9" in afc.lanes else Lane(afc, p, "lane9", "T9", afc.ext), 0, False, False, True, object()),
                 lambda: afc.TOOL_UNLOAD(Lane(afc, p, "lane9", "T9", afc.ext), True, False, True, object())):
        try:
            call()
            emsg = None
        except TypeError as e:
            emsg = str(e)
        check("AFC DEV's extra TOOL_LOAD/TOOL_UNLOAD arguments by position: no TypeError", emsg is None, emsg)
    del LOG[:]
    afc.TOOL_LOAD(afc.lanes["lane2"], **afc_kw(g))
    afc.TOOL_UNLOAD(afc.lanes["lane2"], **afc_kw(g))
    g.locked -= 1
    check("AFC's Load and Unload buttons run the bridge's, never AFC's own",
          "feed T1 following=lane2" in LOG and any(l.startswith("lane_move lane2") for l in LOG)
          and "AFC TOOL_LOAD ran" not in LOG and "AFC TOOL_UNLOAD ran" not in LOG, LOG)

    # ---- a paused print ----
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    sv.update({"t0_material": "PLA", "t1_material": "PLA"})
    g.cmd("_INDX_CHANGE_TOOL TOOL=0")
    p.objects["print_stats"].state = "printing"
    p.objects["toolhead"].ext.heater.target = 215.0
    g.cmd("PAUSE")
    r = err(lambda: g.cmd("INDX_BRIDGE_UNLOAD TOOL=1"))
    check("paused: a parked tool cannot be unloaded", r and "only that tool" in r, r)
    del LOG[:]
    g.cmd("INDX_BRIDGE_UNLOAD TOOL=0")
    p.objects["toolhead"].ext.heater.target = 0.0          # INDX's unload turns the heater off
    check("paused: the tool on the head unloads, then the head goes back to the pause position",
          sv["t0_material"] == "NONE" and "run G1 X300.000 Y300.000 F9000" in LOG, [l for l in LOG if l.startswith("run G1")])
    del LOG[:]
    g.cmd("INDX_BRIDGE_LOAD TOOL=0")
    runs = [l for l in LOG if l.startswith("run ")]
    check("paused: the new spool loads without tip shaping (TIP=0), back to the pause position, the print's temperature again",
          "run LOAD_FILAMENT TOOL=0 TYPE=PLA COLOR=ff0000 TIP=0" in runs and "run G1 X300.000 Y300.000 F9000" in runs
          and runs[-1] == "run INDX_SET_TEMP TARGET=215.0 WAIT=0 SRC=INDX_BRIDGE" and synced(afc) == ["lane1"], runs)
    g.cmd("RESUME")
    check("paused: RESUME goes on, no waiting on the lock anywhere", p.objects["print_stats"].state == "printing" and no_deadlock())

    # ---- print start check ----
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    sv.update({"t0_material": "PLA", "t1_material": "NONE"})
    afc.lanes["lane1"].prep_state = False
    g.cmd("INDX_PRINT_START TOOLS=0,1,2")
    says = [l for l in LOG if l.startswith("say INDX Bridge !")]
    check("print start: a spool that is out and an empty tool with a ready lane are named",
          len(says) == 1 and "T0: lane1's spool is out" in says[0] and "T1 is empty but lane2" in says[0] and "T2 is empty but lane3" in says[0], says)
    p.objects["print_stats"].state = "standby"
    p.objects["gcode_macro _INDX_BRIDGE"].variables["print_check"] = "stop"
    r = err(lambda: g.cmd("INDX_PRINT_START TOOLS=0"))
    check("print start: with the check on stop, it stops the start", r and "print start stopped" in r, r)
    p.objects["print_stats"].state = "standby"
    p.objects["gcode_macro _INDX_BRIDGE"].variables["print_check"] = "off"
    del LOG[:]
    g.cmd("INDX_PRINT_START TOOLS=0")
    check("print start: off says nothing", not any("INDX Bridge !" in l for l in LOG), LOG)

    # a remapped print (slicer T0 on T1, T1 on T2): INDX's DOCKS are docks already
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    sv.update({"t0_material": "PLA", "t1_material": "NONE", "t2_material": "PLA"})
    p.objects["print_stats"].state = "printing"
    remap.state, remap.map = "ok", {0: 1, 1: 2}
    del LOG[:]
    p.indx.ev("before_prime", docks="1,2", first=1)
    says = [l for l in LOG if l.startswith("say INDX Bridge !")]
    check("print start, a remapped print: the docks INDX names are checked as they are, not put through the map again",
          len(says) == 1 and says[0].count("T1 is empty but lane2") == 1 and "T2" not in says[0], says)

    lost_filament()
    before_the_push()
    stops_and_pauses()

    # ---- colors ----
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    sv.update({"t0_material": "PLA", "t0_color": "00ff00", "t1_material": "NONE"})
    g.cmd("INDX_BRIDGE_SYNC COLORS=1")
    check("sync COLORS=1: AFC's color into INDX for loaded tools only",
          "run INDX_SET_MATERIAL TOOL=0 TYPE=PLA COLOR=ff0000" in LOG and not any("INDX_SET_MATERIAL TOOL=1" in l for l in LOG), LOG)
    sv.update({"t2_material": "PCTG", "t2_color": "", "t2_temp": 255})
    g.cmd("INDX_BRIDGE_SYNC COLORS=1")
    check("sync COLORS=1: the temperature the tool was loaded at stays (INDX would record the preset's, or 0 with no preset)",
          "run INDX_SET_MATERIAL TOOL=2 TYPE=PCTG COLOR=ff0000 TEMP=255" in LOG, LOG)


class Died(BaseException):
    """Klipper stops in the middle of a move (an emergency stop, a shutdown)."""


def lost_filament():
    """The filament somewhere between the load sensor and the gears: known,
    saved, and taken home before anything pushes the lane."""
    def start(tip=0.0, saved=None, **kw):
        def pre(p, afc):
            p.objects["save_variables"].allVariables.update(saved or {})
            if kw.get("pre"):
                kw["pre"](p, afc)
            for l in afc.lanes.values():
                l.path = 940.0
            afc.lanes["lane1"].tip = tip
        p, afc, api, remap, b = setup(pre=pre)
        return p, afc, b, afc.lanes["lane1"], p.objects["save_variables"].allVariables

    def loads_from_home(what, p, b, lane):
        """The next load: home first, then one push that never runs into the gears unwatched."""
        lane.blind_past_gears = 0.0
        del LOG[:]
        r = err(lambda: p.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA"))
        seq = [l.split()[0] for l in LOG if l.startswith(("lane_move lane1 -", "ram lane1"))]
        check(what + ": the next load takes the lane home first, then pushes, nothing past the gears unwatched",
              r is None and seq == ["lane_move", "ram"] and lane.blind_past_gears == 0.0 and b.lost == set(), (r, seq, lane.blind_past_gears, b.lost))

    def dies_in(lane, name):
        real = getattr(lane, name)

        def half(*a, **kw):
            real(*a, **kw)
            lane.tip = 500.0
            raise Died()
        half.__wrapped__ = real              # its signature: the bridge reads whether AFC wants a context
        setattr(lane, name, half)

    # INDX's cold pull leaves the plug in the tube
    def cold(p, afc):
        def run(c):
            p.gcode.run_script_from_command("_TC_LATCH_MOVE E=-10 F=2400 I=99\n_TC_LATCH_MOVE E=-65 F=900 I=99")
            p.indx.sv["t0_material"] = "NONE"
            p.indx.ev("filament_state", tool=0, loaded=0)
        p.gcode.register_command("_INDX_COLD_PULL_RUN", run)
    p, afc, b, lane, sv = start(pre=cold)
    p.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
    p.gcode.cmd("_INDX_COLD_PULL_RUN TOOL=0 HOT=220 PULL=90")
    p.reactor.run()
    check("cold pull: the filament is known to be in the tube, also in save_variables", b.lost == {0} and sv.get("indx_bridge_lost") == [0], (b.lost, sv))
    check("cold pull: said once, not as a tool marked empty by hand", not any("is recorded empty" in m for m in p.gcode.info), p.gcode.info[-3:])
    loads_from_home("cold pull", p, b, lane)

    # Klipper stops in the middle of the push, of the pull, of the calibration
    for what, cmd, loaded, dies in (("a stop in the push", "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA", False, "move_to"),
                                    ("a stop in the unload's pull", "INDX_BRIDGE_UNLOAD LANE=lane1", True, "move_advanced"),
                                    ("a stop in the calibration", "INDX_BRIDGE_CALIBRATE LANE=lane1", False, "move_to")):
        p, afc, b, lane, sv = start()
        if loaded:
            p.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
        dies_in(lane, dies)
        try:
            p.gcode.cmd(cmd)
            died = False
        except Died:
            died = True
        check(what + ": saved before the lane moves", died and sv.get("indx_bridge_lost") == [0], sv)
        saved = dict(sv, t0_material="NONE")
        p, afc, b, lane, sv = start(tip=500.0, saved=saved)
        loads_from_home(what + ", restarted", p, b, lane)

    # stopped at the gears: the buffer is compressed, the tool on the head, nothing homed
    p, afc, b, lane, sv = start(tip=950.0, saved={"indx_bridge_lost": [0], "active_tool": 0})
    p.objects["toolhead"].homed = ""
    p.gcode.register_command("G28", lambda c: LOG.append("homed, filament at %.0f" % lane.tip))
    del LOG[:]
    r = err(lambda: p.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA"))
    check("stopped with the filament at the gears: not refused for the compressed buffer, and the lane is home before G28 (which would "
          "park the tool and pick it up onto the filament)", r is None and "homed, filament at 0" in LOG, (r, LOG))

    # recorded empty by hand (the INDX page; what INDX asks for after a misload)
    p, afc, b, lane, sv = start()
    p.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")

    def mark_empty(c):
        sv["t%d_material" % c.get_int("TOOL")] = ""
        p.indx.ev("filament_state", tool=c.get_int("TOOL"), loaded=0)
    p.gcode.register_command("MARK_EMPTY", mark_empty)
    del LOG[:]
    p.gcode.cmd("MARK_EMPTY TOOL=0")
    p.reactor.run()
    check("a tool recorded empty by hand: its lane is known to be somewhere in the tube, nothing moves, said so",
          b.lost == {0} and synced(afc) == [] and not any(l.startswith("lane_move") for l in LOG)
          and any("T0 is recorded empty" in m for m in p.gcode.info), (b.lost, p.gcode.info[-2:]))
    lane.tip = 700.0
    loads_from_home("recorded empty by hand", p, b, lane)
    p.gcode.cmd("INDX_BRIDGE_UNLOAD LANE=lane1")
    p.reactor.run()
    check("an unload of the bridge's is not one by hand: nothing left marked", b.lost == set() and lane.tip == 0.0, (b.lost, lane.tip))
    p.gcode.cmd("INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
    p.gcode.cmd("INDX_UNLOAD TOOL=0 CONFIRM=1")
    p.reactor.run()
    check("... nor is INDX's own unload", b.lost == set() and lane.tip == 0.0, (b.lost, lane.tip))

    # AFC's own mark alone (an older bridge's cold pull, filament moved by AFC)
    p, afc, b, lane, sv = start(tip=600.0)
    lane.loaded_to_hub = True
    loads_from_home("only AFC knows the filament is past the load sensor", p, b, lane)

    # a finished load says where the filament is, however it was fed
    p, afc, b, lane, sv = start(saved={"indx_bridge_lost": [0]})
    p.gcode.cmd("LOAD_FILAMENT TOOL=0 TYPE=PLA RAM=0")
    check("a load that finished clears the mark", b.lost == set() and sv.get("indx_bridge_lost") == [], b.lost)

    # an eject of a lane pushed to its tool
    p, afc, b, lane, sv = start(tip=946.0, saved={"indx_bridge_rammed": [0]})
    p.gcode.locked += 1
    afc.LANE_UNLOAD(lane, **afc_kw(p.gcode))
    p.gcode.locked -= 1
    check("eject of a lane at its tool's gears that does not come out: remembered as in the tube, not forgotten; AFC told to bring it home first",
          b.rammed == set() and b.lost == {0} and lane.loaded_to_hub, (b.rammed, b.lost, lane.loaded_to_hub))
    lane.raw_load_state = False
    p.gcode.locked += 1
    afc.LANE_UNLOAD(lane, **afc_kw(p.gcode))
    p.gcode.locked -= 1
    check("... and out of the lane: nothing left marked", b.lost == set(), b.lost)

    # gears that may hold filament from a load that stopped part way
    p, afc, b, lane, sv = start(saved={"indx_bridge_fed": {0: 215.0}})
    del LOG[:]
    for c in ("INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA", "INDX_BRIDGE_CALIBRATE LANE=lane1"):
        r = err(lambda: p.gcode.cmd(c))
        check("%s with gears that may hold filament: refused, nothing moved" % c.split()[0],
              r and "INDX_BRIDGE_UNLOAD LANE=lane1" in r and not any(l.startswith(("lane_", "ram ", "run INDX_CHANGE")) for l in LOG), (r, LOG))
    p.gcode.cmd("INDX_BRIDGE_STATUS")
    check("... INDX_BRIDGE_STATUS and get_status show it", "LOAD NOT FINISHED" in p.gcode.info[-1] and b.get_status(0)["fed"] == [0], p.gcode.info[-1])


def before_the_push():
    """What INDX's load refuses once it runs, before the lane moves."""
    p, afc, api, remap, b = setup()
    g, sv = p.gcode, p.objects["save_variables"].allVariables
    p.objects["gcode_macro _INDX_CAM_BED_CHECK"] = Macro()

    def cam(c):
        raise GError("INDX: %s works low over the bed: take the camera off the bed first, nothing moved." % c.get("WHAT"))
    g.register_command("_INDX_CAM_BED_CHECK", cam)

    def still(what, cmd, word):
        del LOG[:]
        r = err(lambda: g.cmd(cmd))
        check("before the push: " + what, r and word in r and not any(l.startswith(("ram ", "lane_", "run INDX_CHANGE_TOOL")) for l in LOG), (r, LOG))
    still("a TYPE INDX has no preset for and no TEMP=", "LOAD_FILAMENT TOOL=0 TYPE=PCTG", "no filament preset for PCTG")
    still("no TYPE= and no TEMP=", "LOAD_FILAMENT TOOL=0", "no TYPE=")
    still("TEMP= over the nozzle's rating", "LOAD_FILAMENT TOOL=0 TYPE=PC TEMP=320", "300 C")
    sv["cam_on_bed"] = 1
    still("the nozzle camera noted on the bed, INDX's own message", "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA", "camera off the bed")
    sv["cam_on_bed"] = 0
    g.cmd("LOAD_FILAMENT TOOL=0 TYPE=PCTG TEMP=255")
    check("a TYPE with no preset and its TEMP= loads as INDX does", "feed T0 following=lane1" in LOG, LOG)

    # calibration: after a long host stall, and what the lanes before a failure got
    p, afc, api, remap, b = setup()
    g = p.gcode
    for l in afc.lanes.values():
        l.path = 1200.0
    p.objects["gcode_macro _INDX_STALL_HOLD"] = Macro()
    held = [True]

    def hold(c):
        if held[0]:
            raise GError("%s: Klipper was held up 3.0 s. Nothing moved." % c.get("WHAT"))
    g.register_command("_INDX_STALL_HOLD", hold)
    del LOG[:]
    r = err(lambda: g.cmd("INDX_BRIDGE_CALIBRATE LANE=lane1"))
    check("calibrate right after Klipper was held up: INDX's wait counts, nothing moved",
          r and "INDX_BRIDGE_CALIBRATE: Klipper was held up" in r and not any(l.startswith("lane_") for l in LOG), (r, LOG))
    held[0] = False
    afc.lanes["lane4"].homing_fails = True
    b.rammed.add(2)
    del g.info[:]
    r = err(lambda: g.cmd("INDX_BRIDGE_CALIBRATE LANE=ALL"))
    done = [m for m in g.info if m.startswith("INDX Bridge calibration:")]
    # T0 is the reference tool: lane2, then lane4 (fails) before lane1
    check("calibrate ALL: a lane with an unfinished load is left out, and one that fails does not hide the results before it",
          r and "lane4" in r and len(done) == 1 and "lane2 to T1's gears" in done[0]
          and any("not calibrating lane3 (an unfinished load" in m for m in g.info), (r, g.info))


def stops_and_pauses():
    # INDX_STOP in a load of every lane: one run, as INDX_LOAD_ALL
    p, afc, api, remap, b = setup()
    g = p.gcode
    p.objects["indx_load_stop"] = object()
    said, asked = [], []

    def stop(c):
        said.append(c.get_raw_command_parameters())
        if c.get("AT", "") == "next" and c.get("ARM", "") == "2" and asked:
            raise GError("INDX_LOAD_ALL: stopped by INDX_STOP before the load of T2.")
    g.register_command("_INDX_LOAD_STOP", stop)
    g.cmd("INDX_BRIDGE_LOAD_ALL TYPE=PLA")
    check("load all: armed once for all its tools, asked before each, off at the end",
          said[0] == "ARM=1 CHAIN=1" and [s for s in said if "AT=next" in s] == ["ARM=%d CHECK=1 AT=next" % d for d in (1, 2, 3, 0)]
          and said[-1] == "CHAIN=0", said)
    p, afc, api, remap, b = setup()
    p.objects["indx_load_stop"] = object()
    asked.append(True)
    p.gcode.register_command("_INDX_LOAD_STOP", stop)
    r = err(lambda: p.gcode.cmd("INDX_BRIDGE_LOAD_ALL TYPE=PLA"))
    check("load all: INDX_STOP while T1's tip is formed ends it before T2",
          r and "INDX_STOP" in r and [l for l in LOG if l.startswith("feed")] == ["feed T1 following=lane2"], (r, LOG))

    # the temperature a paused load goes back to is this pause's print's
    def reload_in_pause(p, target, typ, pos, how="PAUSE"):
        heat = p.objects["toolhead"].ext.heater
        p.objects["virtual_sdcard"].pos = pos
        p.objects["print_stats"].state, heat.target = "printing", target
        p.gcode.cmd(how)
        p.gcode.cmd("INDX_BRIDGE_UNLOAD TOOL=0")
        heat.target = 0.0
        p.objects["AFC"].lanes["lane1"].rammed = False       # the buffer, free again
        del LOG[:]
        p.gcode.cmd("INDX_BRIDGE_LOAD TOOL=0 TYPE=%s" % typ)
        return [l for l in LOG if "SRC=INDX_BRIDGE" in l]

    class Sd:
        pos = 0

        def get_status(self, t):
            return {"file_position": self.pos}
    for what, how in (("the first pause ended in a cancel", "PAUSE"), ("INDX held the print itself (its base PAUSE)", "BASE_PAUSE")):
        def base(p, afc):
            p.objects["virtual_sdcard"] = Sd()
            p.gcode.register_command("BASE_PAUSE", p.indx.c_pause)
        p, afc, api, remap, b = setup(pre=base)
        sv = p.objects["save_variables"].allVariables
        sv["t0_material"] = "PETG"
        p.gcode.cmd("_INDX_CHANGE_TOOL TOOL=0")
        first = reload_in_pause(p, 250.0, "PETG", 1000)
        p.objects["pause_resume"].is_paused = False          # ended without AFC's RESUME
        second = reload_in_pause(p, 210.0, "PLA", 2000, how)
        check("paused load: %s, and the next pause's load goes back to its own temperature (0.3.14: 250 for a PLA print)" % what,
              first == ["run INDX_SET_TEMP TARGET=250.0 WAIT=0 SRC=INDX_BRIDGE"]
              and second == ["run INDX_SET_TEMP TARGET=210.0 WAIT=0 SRC=INDX_BRIDGE"], (first, second))


def spool_join(remap_cls, tag):
    fake = remap_cls is Remap

    def start(p, remap, tools="0,1", partner=None, others="PLA"):
        sv = p.objects["save_variables"].allVariables
        for d in range(4):
            sv.update({"t%d_material" % d: "PLA" if d == 0 else others, "t%d_color" % d: "ff0000", "t%d_nozzle" % d: 0.4})
        p.gcode.cmd("_INDX_CHANGE_TOOL TOOL=0")
        p.gcode.cmd("INDX_PRINT_START TOOLS=%s" % tools)
        p.reactor.run()
        if fake:
            remap.partner = partner or {}
        del LOG[:]

    p, afc, api, remap, b = setup(remap_cls=remap_cls)
    g = p.gcode
    sv = p.objects["save_variables"].allVariables
    check(tag + "join: INDX is told this manager only feeds the tools", remap._manager() is None)
    check(tag + "join: the lanes' prep sensors are INDX's runout sensors",
          remap.dock_of == {"lane%d_prep" % (d + 1): d for d in range(4)} and remap.sensors[2] is afc.lanes["lane3"].fila_prep.runout_helper
          and b.events_ok, remap.dock_of)
    start(p, remap, partner={0: 1})
    check(tag + "join: INDX's plan runs with the bridge as tool manager (state ok)", remap.state == "ok", remap.state)
    afc.lanes["lane1"].prep_switch(False)
    p.reactor.run()
    check(tag + "runout on the printing tool: INDX's spool join switches to the partner, once",
          [l for l in LOG if l.startswith("spool join")] == ["spool join T0 -> T1"] and sv["active_tool"] == 1, LOG)
    check(tag + "runout: AFC does not pause, and nothing waits on the G-code lock",
          "afc pause_runout lane1" not in LOG and "INDX PAUSE" not in LOG and no_deadlock(), LOG)
    check(tag + "runout: the partner's lane is synced after the join", synced(afc) == ["lane2"], synced(afc))
    check(tag + "runout: the slicer's T0 now goes to T1", remap.slicer_to_dock(0) == 1)
    del LOG[:]
    g.cmd("T0")
    check(tag + "after the join: AFC's T0 from the file stays on T1", "run _INDX_CHANGE_TOOL TOOL=1 KEEP_F=1" in LOG, LOG)
    afc.lanes["lane1"].prep_switch(True)
    check(tag + "a new spool in the lane clears INDX's ran-out mark", 0 not in remap.ran_out, remap.ran_out)

    p, afc, api, remap, b = setup(remap_cls=remap_cls)
    start(p, remap, others="PETG")
    afc.lanes["lane1"].prep_switch(False)
    p.reactor.run()
    check(tag + "runout without a partner: the print pauses once (INDX's), AFC's pause stays out",
          LOG.count("INDX PAUSE") == 1 and "afc pause_runout lane1" not in LOG and no_deadlock(), LOG)

    p, afc, api, remap, b = setup(remap_cls=remap_cls)
    start(p, remap, partner={0: 1})
    afc.lanes["lane1"].fila_prep.runout_helper.mute = True
    afc.lanes["lane1"].prep_switch(False)
    p.reactor.run()
    check(tag + "runout with no Klipper event (inside its event delay): AFC's detection goes to INDX's join",
          [l for l in LOG if l.startswith("spool join")] == ["spool join T0 -> T1"] and "afc pause_runout lane1" not in LOG and no_deadlock(), LOG)

    p, afc, api, remap, b = setup(remap_cls=remap_cls)
    start(p, remap, partner={0: 1})
    afc.lanes["lane2"].prep_switch(False)          # the partner's own spool is out (parked)
    p.reactor.run()
    del LOG[:]
    afc.lanes["lane1"].prep_switch(False)
    p.reactor.run()
    if fake:
        check(tag + "(the fake has no partner rules: skipped)", True)
    else:
        check(tag + "a partner whose own spool is out is not chosen: the next one is",
              [l for l in LOG if l.startswith("spool join")] == ["spool join T0 -> T2"], LOG)

    p, afc, api, remap, b = setup(remap_cls=remap_cls)
    start(p, remap, partner={0: 1})
    p.objects["gcode_macro _INDX_BRIDGE"].variables["spool_join"] = False
    g = p.gcode
    g.cmd("INDX_BRIDGE_SYNC")
    check(tag + "setting off: the sensors are taken back from INDX, the manager gate is INDX's again",
          remap.dock_of == {} and remap._manager() is not None, remap.dock_of)
    afc.lanes["lane1"].runout_lane = "lane2"
    del LOG[:]
    afc.lanes["lane1"].prep_switch(False)
    p.reactor.run()
    check(tag + "setting off, AFC infinite spool set: AFC pauses (never its lane swap into one extruder)",
          "afc pause_runout lane1" in LOG and "afc infinite_runout lane1" not in LOG and not any(l.startswith("spool join") for l in LOG), LOG)

    p, afc, api, remap, b = setup(remap_cls=remap_cls)
    start(p, remap, partner={0: 1})
    g = p.gcode
    g.cmd("INDX_RUNOUT DOCK=0")
    p.reactor.run()
    check(tag + "INDX_RUNOUT DOCK=0: the join runs after the command, no waiting on the lock (stock beta.5 waits forever here)",
          [l for l in LOG if l.startswith("spool join")] == ["spool join T0 -> T1"] and no_deadlock(), LOG)
    g.cmd("INDX_RUNOUT DOCK=0 PRESENT=1")
    check(tag + "INDX_RUNOUT PRESENT=1 is INDX's own", 0 not in remap.ran_out)

    # beta.5: a second runout while a join is on its way back
    p, afc, api, remap, b = setup(remap_cls=remap_cls)
    start(p, remap, "0,1,3", partner={0: 1, 1: 3})
    g = p.gcode
    sv = p.objects["save_variables"].allVariables
    orig = p.indx.c_indx_spool_join
    state = {"done": False}

    def join_with_second_runout(gc):
        if remap.join.get("to") == 1 and not state["done"]:
            state["done"] = True
            LOG.append("spool join T0 -> T1")
            p.indx.change(1)
            if 2 not in remap.ran_out:
                remap.ran_out.append(2)          # (real partner rules: T2 is out of the running)
            remap.ran_out.append(1)
            remap._start_join(1, 3)              # T1 runs out now: queued, a join is running
            g.run_script_from_command("_INDX_REMAP_JOINED")
            return
        orig(gc)
    g.register_command("_INDX_SPOOL_JOIN", None)
    g.register_command("_INDX_SPOOL_JOIN", join_with_second_runout)
    afc.lanes["lane1"].prep_switch(False)
    p.reactor.run()
    check(tag + "beta.5 queued join (a second runout during a join): starts after the first, no waiting on the lock (stock waits forever)",
          no_deadlock() and sv["active_tool"] == 3 and "spool join T1 -> T3" in LOG, LOG)

    # beta.5: the runout arrives while its tool is being picked up
    p, afc, api, remap, b = setup(remap_cls=remap_cls)
    start(p, remap, partner={1: 3})
    sv = p.objects["save_variables"].allVariables
    sv["t2_material"] = sv["t0_material"] = "PETG"

    def busy(on):
        if fake:
            remap.change_busy = on
        p.objects["gcode_macro _TOOLCHANGE_VARS"].variables["change_busy"] = 1 if on else 0
    busy(True)                                   # the change to T1 is running, T1 already on the head
    sv["active_tool"] = 1
    p.reactor.tick()
    afc.lanes["lane2"].prep_switch(False)
    p.reactor.run()
    check(tag + "beta.5 runout during a tool change: held until the change ends",
          remap.join_busy in ((1, 3), [(1, 3)]) and not any(l.startswith("spool join") for l in LOG), (remap.join_busy, LOG))
    busy(False)
    p.reactor.tick()
    check(tag + "beta.5 runout during the pickup of the empty tool: the join starts after the change (stock only remaps: the tool prints on empty)",
          "spool join T1 -> T3" in LOG and sv["active_tool"] == 3 and no_deadlock(), LOG)
    # beta.7: INDX leaves runouts to a registered tool manager; the bridge
    # keeps INDX's spool join deciding (it feeds the tools, it does not own them)
    check(tag + "the bridge is INDX's tool manager and INDX's spool join still decides (beta.7: no 'Left to the tool manager')",
          getattr(api.manager, "name", "") == "indx_bridge" and not any("Left to the tool manager" in str(l) for l in LOG), LOG)
    fixed = b._remap_fixed()
    wrapped = "INDX_RUNOUT" in b.prev and "_INDX_REMAP_JOINED" in b.prev
    check(tag + ("INDX's spool join is fixed (beta.7): the bridge's INDX_RUNOUT / _INDX_REMAP_JOINED workarounds stand aside"
                 if fixed else "INDX's spool join is beta.5/6: the bridge's workarounds are in place"),
          (not wrapped) if fixed else wrapped, (fixed, sorted(b.prev)))


run_all()
spool_join(Remap, "")


def version_strings():
    """The version INDX reports for the bridge (INDX_TOOL_MANAGER, INDX_STATUS,
    INDX Suite's support log) comes from the version: line of
    macros/indx_bridge.cfg, not from the module. The guide tells you to check
    it after an update, so it has to be the module's VERSION."""
    import re
    root = os.path.join(HERE, "..")
    cfg = open(os.path.join(root, "macros", "indx_bridge.cfg"), encoding="utf-8").read()
    m = re.search(r"^\[indx_extension indx_bridge\][^\[]*?^version:\s*(\S+)", cfg, re.M | re.S)
    check("the version INDX reports ([indx_extension] version:) is the module's VERSION",
          m is not None and m.group(1) == indx_bridge.VERSION, (m.group(1) if m else None, indx_bridge.VERSION))
    guide = open(os.path.join(root, "docs", "indx-bridge.md"), encoding="utf-8").read()
    named = set(re.findall(r"indx_bridge (\d+\.\d+\.\d+)", guide))
    check("the guide's INDX_TOOL_MANAGER answers name the module's VERSION",
          named == {indx_bridge.VERSION}, (sorted(named), indx_bridge.VERSION))


version_strings()


def afc_contexts():
    """AFC v1.3.0: what each AFC call got. A wrong one already failed where it
    was made (afc_ctx); here: each kind of caller passes its own."""
    seen = set(CTX)
    check("AFC 1.3: the ram (a bridge command) passes the command's gcmd", ("load_then_home", "gcmd") in seen, sorted(seen))
    check("AFC 1.3: lane moves of a bridge command pass its gcmd", ("move_to", "gcmd") in seen, sorted(seen))
    check("AFC 1.3: syncs from INDX's events (inside an INDX command) pass sub_command",
          ("sync_to_extruder", "sub_command") in seen and ("unsync_to_extruder", "sub_command") in seen, sorted(seen))
    check("AFC 1.3: handle_activate_extruder gets its context", any(k[0] == "handle_activate_extruder" for k in seen), sorted(seen))
    check("AFC 1.3: a runout's context from AFC (callback) is handed back to AFC's own handler",
          ("_perform_pause_runout", "callback") in seen, sorted(seen))
    check("AFC 1.3: AFC_error gets a context", any(k[0] == "AFC_error" for k in seen), sorted(seen))
    check("AFC 1.3: AFC's tool loaded/unloaded record gets a context (a loaded tool picked up or parked)",
          any(k[0] == "set_tool_loaded" for k in seen) and any(k[0] == "set_tool_unloaded" for k in seen), sorted(seen))
    check("AFC 1.3: nothing waited on its own lock", not any(l.startswith("DEADLOCK") for l in ALL_LOG), [l for l in ALL_LOG if l.startswith("DEADLOCK")])


if NEW_AFC:
    afc_contexts()

# ---- the same against INDX's real indx_remap.py ----------------------------
real = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("INDX_REMAP_PY", "")
if real:
    import importlib.util
    spec = importlib.util.spec_from_file_location("indx_remap_real", real)
    rm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rm)

    class RealRemap(rm.IndxRemap):
        def __init__(self, printer):
            printer.objects.setdefault("configfile", types.SimpleNamespace(get_status=lambda t: {"settings": {}}))
            rm.IndxRemap.__init__(self, Config(printer, {"runout_sensors": "", "join_retract": 0.8, "remap": True, "spool_join": True}))

    print("\n--- with INDX's own indx_remap.py: %s" % real)
    spool_join(RealRemap, "real: ")

    # INDX's own INDX_STOP (indx_api.py's LoadStop) in a load of every lane
    ap = os.path.join(os.path.dirname(os.path.abspath(real)), "indx_api.py")
    if os.path.exists(ap) and "class LoadStop" in open(ap, encoding="utf-8").read():
        spec = importlib.util.spec_from_file_location("indx_api_real", ap)
        am = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(am)
        for at in ("tip", "never"):
            def with_stop(p, afc):
                ls = p.objects["indx_load_stop"] = am.LoadStop(p)
                g, load = p.gcode, p.gcode.register_command("LOAD_FILAMENT", None)

                def indx_load(c):
                    t = c.get_int("TOOL")
                    g.run_script_from_command("_INDX_LOAD_STOP ARM=%d" % t)
                    load(c)
                    g.run_script_from_command("_INDX_LOAD_STOP END=1")
                    LOG.append("tip T%d formed" % t)
                    if at == "tip" and t == 1:
                        ls.request()                 # INDX_STOP arrives now
                g.register_command("LOAD_FILAMENT", indx_load)
            p, afc, api, remap, b = setup(pre=with_stop)
            r = err(lambda: p.gcode.cmd("INDX_BRIDGE_LOAD_ALL TYPE=PLA"))
            tips = [l for l in LOG if l.startswith("tip ")]
            if at == "tip":
                check("real: INDX_STOP while one tool of INDX_BRIDGE_LOAD_ALL forms its tip: the tools after it are not loaded",
                      tips == ["tip T1 formed"] and r and "stopped by INDX_STOP" in r, (tips, r))
            else:
                check("real: without a stop every lane loads, and INDX's stop is off again",
                      r is None and len(tips) == 4 and not p.objects["indx_load_stop"].running(), (r, tips))

    # INDX's own print check, with the ids the bridge gives it
    pf = os.path.join(os.path.dirname(os.path.abspath(real)), "indx_preflight.py")
    if os.path.exists(pf) and hasattr(rm.IndxRemap, "cmd_PLAN"):
        spec = importlib.util.spec_from_file_location("indx_preflight", pf)
        pm = importlib.util.module_from_spec(spec)
        sys.modules["indx_preflight"] = pm
        spec.loader.exec_module(pm)

        def with_check(p, afc):
            sv, g = p.objects["save_variables"].allVariables, p.gcode
            c = Config(p, {})
            c.getchoice = lambda k, choices, d=None: choices[d]
            pre = p.objects["indx_preflight"] = pm.IndxPreflight(c)
            pre.asked, pre.need = [], 200.0
            grams = {12: 80.0, 34: 900.0}

            def fetch(filename, spools):
                pre.asked.append(dict(spools))
                return {"meta": {"filament_type": "PLA", "filament_weights": [pre.need]},
                        "spools": {t: grams[i] for t, i in spools.items() if i in grams}, "error": ""}
            pre._fetch_blocking = fetch
            p.objects["print_stats"].get_status = lambda t: {"state": "printing", "filename": "x.gcode"}
            p.objects["gcode_macro INDX_SET_SPOOL"] = Macro()
            g.register_command("INDX_SET_SPOOL", lambda k: sv.__setitem__("t%d_spool" % k.get_int("TOOL"), k.get_int("ID")))
            sv["t0_material"] = "PLA"
            g.p = p
        p, afc, api, remap, b = setup(remap_cls=RealRemap, pre=with_check)
        g, pre = p.gcode, p.objects["indx_preflight"]
        for sid, short in ((12, True), (34, False)):
            afc.lanes["lane1"].spool_id = sid
            pre.cache = None
            r = err(lambda: (g.cmd("INDX_REMAP_PLAN TOOL=0"), g.cmd("INDX_PREFLIGHT TOOL=0")))
            check("real: INDX's print check with lane1's spool at %s g, the file needs 200 g: %s" % ((80, "stopped") if short else (900, "goes on")),
                  pre.asked[-1] == {0: sid} and (("80 g left, the file needs 200 g" in (r or "")) if short else r is None), (r, pre.asked))
        # grams nobody knows never stop a print, however much the file needs
        pre.need = 5000.0
        for sid, spoolman, what in ((None, None, "no Spoolman"), (12, None, "no Spoolman, an old id in AFC"),
                                    (77, "http://x", "Spoolman set up but no answer for the spool"), (None, "http://x", "Spoolman set up, no spool on the lane")):
            afc.spoolman, afc.lanes["lane1"].spool_id, pre.cache = spoolman, sid, None
            del g.info[:]
            r = err(lambda: (g.cmd("INDX_REMAP_PLAN TOOL=0"), g.cmd("INDX_PREFLIGHT TOOL=0")))
            check("real: INDX's print check, a 5000 g file, %s: the print goes on, no word about a spool" % what,
                  r is None and g.info and not any("spool" in m for m in g.info), (r, g.info))
else:
    print("\n(give the path of INDX's klipper_extras/indx_remap.py to run the spool join tests against it too)")

print("\n%s%s" % ("AFC v1.3.0 fakes: " if NEW_AFC else "", "all ok" if not FAILS else "%d FAILED: %s" % (len(FAILS), "; ".join(FAILS))))
rc = 1 if FAILS else 0
if not os.environ.get("INDX_BRIDGE_TEST_AFC"):
    # the same again against AFC v1.3.0's signatures (see NEW_AFC)
    import subprocess
    print("\n=== again with AFC v1.3.0's signatures (INDX_BRIDGE_TEST_AFC=1.3)")
    sys.stdout.flush()
    rc |= subprocess.run([sys.executable, os.path.abspath(__file__)] + sys.argv[1:],
                         env=dict(os.environ, INDX_BRIDGE_TEST_AFC="1.3")).returncode
sys.exit(rc)
