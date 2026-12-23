#!/usr/bin/env python3
# The bridge against AFC's own code (real_afc.py): AFC's lanes, buffers, unit,
# spools, errors, PREP and commands as they are in the checkout, on pretend
# motors, switches and filament. test_indx_bridge.py's stand-ins for AFC are
# written by hand and can be wrong about what AFC returns; these cannot.
#
#   python3 tests/test_real_afc.py ~/AFC-Klipper-Add-On
#
# AFC v1.3.0 or newer (main and DEV). Not covered: real timing, Klipper's own
# homing and motion code, a printer.
import logging
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "klipper_extras"))
os.environ["INDX_BRIDGE_TEST_AFC"] = "1.3"
root = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("AFC_DIR", "")
if not root:
    print("Give AFC's folder: python3 tests/test_real_afc.py ~/AFC-Klipper-Add-On")
    sys.exit(2)
extras = os.path.join(os.path.abspath(os.path.expanduser(root)), "extras")
if not os.path.exists(os.path.join(extras, "AFC_lane.py")):
    print("No AFC in %s (extras/AFC_lane.py is missing)" % root)
    sys.exit(2)

import real_afc                                                   # noqa: E402
from fakes import FAILS, LOG, GError, check, err, no_deadlock     # noqa: E402


class Errors(logging.Handler):
    """What was logged as an error: an exception the bridge or AFC caught is
    a failure here too, not only one that got out."""
    seen = []

    def emit(self, record):
        import traceback
        t = record.getMessage()
        if record.exc_info:
            t += ": " + traceback.format_exception(*record.exc_info)[-1].strip()
        self.seen.append(t)


logging.getLogger().handlers = [Errors(level=logging.ERROR)]
afc_mod = real_afc.install_modules(extras)
print("AFC %s from %s\n" % (afc_mod.AFC_VERSION, root))
LIMIT = 15.0       # mm: more than this pressed into a buffer means a push nothing watched went on past the gears


def setup(**kw):
    p, afc, indx, remap, b = real_afc.setup(afc_mod, **kw)
    return p, afc, indx, remap, b, p.world.filament(1), afc.lanes["lane1"]


def cmd(p, line):
    assert line.split()[0] in p.gcode.ready_gcode_handlers, "no command %s" % line.split()[0]
    e = err(lambda: p.gcode.cmd(line))
    p.reactor.run()
    return e


def on_gears(f):
    return f.held and abs((f.feed - f.tip) - f.comp) < 3.0


# ---- start ----
p, afc, indx, remap, b, f, lane = setup()
sv = p.objects["save_variables"].allVariables
check("start: the bridge is on, no warnings", b.enabled and not b.warnings, (b.why_off, b.warnings))
check("start: nothing synced, no AFC lane loaded", indx.following() == "none" and afc.function.get_current_lane_obj() is None, indx.following())
h = p.gcode.ready_gcode_handlers
check("start: AFC's own T0 to T3, CHANGE_TOOL, LANE_UNLOAD, SET_SPOOL_ID are there",
      all(c in h for c in ("T0", "T3", "CHANGE_TOOL", "LANE_UNLOAD", "SET_SPOOL_ID")), sorted(h))
check("start: none of the commands is AFC's again after its PREP", b._commands_state() == [], b._commands_state())

# ---- load, tool change, unload, load again ----
r = cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
check("load: done, the filament in T0's gears", r is None and on_gears(f) and f.tip > f.path, (r, f.feed, f.tip))
check("load: nothing pushed on past the gears", f.most < LIMIT, f.most)
check("load: AFC has lane1 in the tool, the lane is on the extruder, its buffer trims it",
      afc.function.get_current_lane_obj() is lane and indx.following() == "lane1" and lane.buffer_obj.enable, (indx.following(), lane.buffer_obj.enable))
r = cmd(p, "INDX_BRIDGE_LOAD LANE=lane2 TYPE=PLA")
check("a second load: lane2 follows, lane1 does not", r is None and indx.following() == "lane2", (r, indx.following()))
before = f.feed, f.tip
r = cmd(p, "T0")
check("AFC's T0 (its own command): INDX's tool change, lane1 follows again", r is None and sv["active_tool"] == 0 and indx.following() == "lane1", (r, indx.following()))
check("a tool change moves no parked filament", (f.feed, f.tip) == before, (before, f.feed, f.tip))
f.most = 0.0
r = cmd(p, "INDX_BRIDGE_UNLOAD LANE=lane1")
check("unload: the filament at the load sensor, the lane's motor off, AFC's lane loaded and not in the tool",
      r is None and 0.0 < f.tip <= 12.0 and lane.load_state and not p.objects["stepper_enable"].enable_lines["AFC_stepper lane1"].on
      and str(lane.status.value) == "Loaded" and afc.function.get_current_lane_obj() is None, (r, f.tip, lane.load_state, lane.status))
check("unload: the pull never pressed more than one part into the buffer", f.most < f.comp + 9.0, f.most)
check("unload: nothing left marked", not b.lost and not b.rammed and not b.fed, (b.lost, b.rammed, b.fed))
f.most = 0.0
r = cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
check("load again: no push past the gears", r is None and on_gears(f) and f.most < LIMIT, (r, f.most))

# ---- calibration ----
p, afc, indx, remap, b, f, lane = setup(filaments={1: lambda x: setattr(x, "path", 2104.0)})
r = cmd(p, "INDX_BRIDGE_CALIBRATE LANE=lane1")
check("calibrate a 2.1 m path: dist_hub 35 mm under it, the filament back at the load sensor",
      r is None and abs(lane.dist_hub - (2104.0 + 6.0 - 5.0 - 35.0)) < 2.0 and 0.0 < f.tip <= 12.0, (r, lane.dist_hub, f.tip))
f.most = 0.0
r = cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
check("calibrate: the load after it stops at the gears", r is None and on_gears(f) and f.most < LIMIT, (r, f.most))

# ---- a snag in the tube ----
p, afc, indx, remap, b, f, lane = setup(filaments={1: lambda x: setattr(x, "path", 1500.0)})
r = cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
check("a path longer than dist_hub: 'did not reach', the lane back at its load sensor",
      r and "did not reach T0's gears" in r and "back at its load sensor" in r and f.tip <= 12.0 and not b.lost, (r, f.tip, b.lost))

# ---- the lane slips on its way home (AFC: homed False, no error) ----
p, afc, indx, remap, b, f, lane = setup()
sv = p.objects["save_variables"].allVariables
cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
f.slip_back = 0.25
r = cmd(p, "INDX_BRIDGE_UNLOAD LANE=lane1")
check("unload, the lane slips a quarter of the way: a second go brings it home", r is None and f.tip <= 12.0 and not b.lost, (r, f.tip, b.lost))
f.slip_back = 0.0
cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
f.slip_back = 0.8
del p.gcode.info[:]
r = cmd(p, "INDX_BRIDGE_UNLOAD LANE=lane1")
check("unload, the lane slips most of the way: an error, not 'back at its load sensor'",
      r and "did not get back to its load sensor" in r and not any("back at its load sensor" in m for m in p.gcode.info) and f.tip > 300.0, (r, f.tip))
check("... remembered, also over a restart, and in the status",
      b.lost == {0} and sv.get("indx_bridge_lost") == [0] and b.get_status(0)["lost"] == [0], (b.lost, sv.get("indx_bridge_lost")))
tip = f.tip
p, afc, indx, remap, b, f, lane = setup(saved=dict(sv), filaments={1: lambda x: (setattr(x, "feed", tip), setattr(x, "tip", tip))})
r = cmd(p, "INDX_BRIDGE_STATUS")
check("... INDX_BRIDGE_STATUS says so after the restart", "SOMEWHERE IN THE TUBE" in p.gcode.info[-1], p.gcode.info[-1])
r = cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
check("the load after it: the lane home first, then one push that stops at the gears",
      r is None and on_gears(f) and f.most < LIMIT and not b.lost, (r, f.feed, f.tip, f.most, b.lost))
p, afc, indx, remap, b, f, lane = setup(saved={"indx_bridge_lost": [0]}, filaments={1: lambda x: (setattr(x, "feed", 600.0), setattr(x, "tip", 600.0))})
r = cmd(p, "INDX_BRIDGE_CALIBRATE LANE=lane1 SAVE=0")
m = re.search(r"([\d.]+) mm measured", p.gcode.info[-1])
check("a calibration after it: home first, so it measures the whole path",
      r is None and m and abs(float(m.group(1)) - (f.path + f.comp)) < 12.0, (r, p.gcode.info[-1]))
p, afc, indx, remap, b, f, lane = setup(saved={"indx_bridge_lost": [0]}, filaments={1: lambda x: (setattr(x, "feed", 600.0), setattr(x, "tip", 600.0))})
r = cmd(p, "INDX_BRIDGE_UNLOAD LANE=lane1")
check("INDX_BRIDGE_UNLOAD on it: only brings the lane home", r is None and f.tip <= 12.0 and not b.lost and not any("INDX_UNLOAD TOOL" in l for l in LOG), (r, f.tip))

# ---- the filament in the tube for other reasons: home first, then one push ----
def loads_from_home(what, p, b, f):
    f.most = 0.0
    r = cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
    check(what + ": the next load stops at the gears", r is None and on_gears(f) and f.most < LIMIT and not b.lost, (r, f.feed, f.tip, f.most, b.lost))


p, afc, indx, remap, b, f, lane = setup()
cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
sv = p.objects["save_variables"].allVariables


def marked_empty(g):
    sv["t0_material"] = ""
    indx.ev("filament_state", tool=0, loaded=0)


p.gcode.register_command("MARK_EMPTY", marked_empty)
f.held, f.feed, f.tip = False, 880.0, 880.0        # pulled out of the gears by hand
f.settle()
cmd(p, "MARK_EMPTY")
loads_from_home("T0 recorded empty by hand", p, b, f)

p, afc, indx, remap, b, f, lane = setup()


def cold_pull(g):
    p.gcode.run_script_from_command("_TC_LATCH_MOVE E=-10 F=2400 I=99\n_TC_LATCH_MOVE E=-65 F=900 I=99")
    indx.sv["t0_material"] = "NONE"
    indx.ev("filament_state", tool=0, loaded=0)


p.gcode.register_command("_INDX_COLD_PULL_RUN", cold_pull)
b._install_commands()
cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
r = cmd(p, "_INDX_COLD_PULL_RUN TOOL=0")
check("cold pull: the lane followed, the filament is out of the gears and still in the tube", r is None and not f.held and f.tip > 800.0 and b.lost == {0}, (r, f.tip, b.lost))
loads_from_home("a cold pull", p, b, f)

for what, at, squeezed in (("Klipper stopped halfway down the tube", 480.0, 0.0), ("Klipper stopped with the filament pressed at the gears", 935.0, 9.0)):
    p, afc, indx, remap, b, f, lane = setup(saved={"indx_bridge_lost": [0]}, filaments={
        1: lambda x: (setattr(x, "tip", at), setattr(x, "feed", at + squeezed))})
    loads_from_home(what, p, b, f)

# an eject AFC cannot finish, of a lane left at its tool's gears
p, afc, indx, remap, b, f, lane = setup(saved={"indx_bridge_rammed": [0]}, filaments={1: lambda x: (setattr(x, "tip", 935.0), setattr(x, "feed", 936.0))})
f.slip_back = 1.0
cmd(p, "LANE_UNLOAD LANE=lane1")
del Errors.seen[:]
check("an eject that fails ('Failed to eject'): the lane is remembered as in the tube", b.lost == {0} and not b.rammed and lane.load_state, (b.lost, b.rammed))
f.slip_back = 0.0
loads_from_home("an eject that failed", p, b, f)
p, afc, indx, remap, b, f, lane = setup(saved={"indx_bridge_rammed": [0]}, filaments={1: lambda x: (setattr(x, "tip", 935.0), setattr(x, "feed", 936.0))})
r = cmd(p, "LANE_UNLOAD LANE=lane1")
short = [l for l in LOG if "eject" in l.lower() and "fail" in l.lower()]
check("an eject of a lane at its tool's gears: all the way out, nothing left marked", r is None and not lane.raw_load_state and not b.lost and not b.rammed and not short,
      (r, f.tip, b.lost, b.rammed, short))

# ---- the switches' reports come after the homing trigger ----
p, afc, indx, remap, b, f, lane = setup()
p.world.lag = 0.1
r = cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
check("a late report from the buffer's switch: the load goes on", r is None and on_gears(f), (r, f.tip))
check("... with no extra push", f.most < LIMIT, f.most)
r = cmd(p, "INDX_BRIDGE_UNLOAD LANE=lane1")
check("... the unload ends with the filament at the load sensor", r is None and f.tip > 0.0 and lane.load_state and f.tip <= 12.0, (r, f.tip, lane.load_state))
r = cmd(p, "INDX_BRIDGE_CALIBRATE LANE=lane1")
check("... and the calibration measures as without it", r is None and abs(lane.dist_hub - (935.0 + 6.0 - 10.0 - 35.0)) < 12.0, (r, lane.dist_hub))

# ---- AFC's homing move itself fails ----
p, afc, indx, remap, b, f, lane = setup()
p.world.failing = "Communication timeout during homing lane1_buffer"
r = cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
check("AFC's homing fails in the push: stops, says where to look, nothing synced",
      r and "AFC's homing move for lane1 failed" in r and indx.following() == "none", (r, indx.following()))
check("... AFC's own error report ran", any("Error occurred when trying to home" in l for l in LOG + Errors.seen), LOG[-8:])
del Errors.seen[:]

# ---- AFC's own buttons ----
p, afc, indx, remap, b, f, lane = setup()
sv = p.objects["save_variables"].allVariables
sv["t0_material"] = "NONE"
lane.material, lane.color = "PETG", "#00FF00"
r = cmd(p, "TOOL_LOAD LANE=lane1")
check("AFC's Load button: the bridge's load, with AFC's material", r is None and on_gears(f) and sv["t0_material"] == "PETG", (r, sv.get("t0_material")))
r = cmd(p, "LANE_UNLOAD LANE=lane1")
check("AFC's Eject on a loaded tool: refused with a reason, nothing moved",
      r is None and on_gears(f) and "still has lane1's filament" in Errors.seen.pop(), (r, f.tip))
r = cmd(p, "TOOL_UNLOAD")
check("AFC's Unload button: the bridge's unload", r is None and f.tip <= 12.0 and sv["t0_material"] == "NONE", (r, f.tip))
r = cmd(p, "LANE_UNLOAD LANE=lane1")
check("AFC's Eject then takes the filament out of the lane", r is None and not lane.raw_load_state and f.tip < 0.0, (r, f.tip))

# ---- a runout in a print, through AFC's switches ----
p, afc, indx, remap, b, f, lane = setup()
sv = p.objects["save_variables"].allVariables
cmd(p, "INDX_BRIDGE_LOAD LANE=lane2 TYPE=PLA")
cmd(p, "INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA")
p.gcode.cmd("INDX_PRINT_START TOOLS=0")
p.reactor.run()
remap.partner = {0: 1}
del LOG[:]
p.world.report(1, "TRG", False, p.reactor.monotonic())
p.reactor.run()
check("the prep switch opens in a print: INDX's spool join goes on with T1, no pause",
      sv["active_tool"] == 1 and indx.following() == "lane2" and not any("PAUSE" in l for l in LOG), (sv["active_tool"], indx.following(), LOG[-12:]))

# ---- PAUSE and RESUME, which AFC's PREP took over ----
r = cmd(p, "PAUSE")
check("PAUSE: INDX's, once, no AFC move", r is None and LOG.count("INDX PAUSE") == 1 and not any(re.match(r"run G[01] ", l) for l in LOG), (r, LOG[-6:]))
r = cmd(p, "RESUME")
check("RESUME: INDX's, no AFC move", r is None and LOG.count("INDX RESUME") == 1 and not any(re.match(r"run G[01] ", l) for l in LOG), (r, LOG[-6:]))

# ---- spool ids, set and fetched by AFC's own spool code ----
def spool(sid, grams, material="PLA"):
    return {"id": sid, "remaining_weight": grams, "initial_weight": 1000, "spool_weight": 190,
            "filament": {"material": material, "density": 1.24, "diameter": 1.75, "color_hex": "112233", "name": "x",
                         "settings_extruder_temp": 215, "settings_bed_temp": 60}}


real_afc.Moonraker.spools = {12: spool(12, 640.0), 34: spool(34, 80.0), 56: spool(56, 900.0)}
p, afc, indx, remap, b, f, lane = setup()
sv = p.objects["save_variables"].allVariables
r = cmd(p, "SET_SPOOL_ID LANE=lane1 SPOOL_ID=12") or cmd(p, "SET_SPOOL_ID LANE=lane2 SPOOL_ID=34")
check("AFC's SET_SPOOL_ID through its Spoolman lookup", r is None and int(lane.spool_id) == 12 and lane.weight == 640.0, (r, lane.spool_id, lane.weight))
r = cmd(p, "INDX_REMAP_PLAN")
check("INDX's print start (INDX_REMAP_PLAN): the ids are in INDX before it reads them",
      r is None and (sv.get("t0_spool"), sv.get("t1_spool"), sv.get("t2_spool")) == (12, 34, None), (r, sv))
cmd(p, "SET_SPOOL_ID LANE=lane1 SPOOL_ID=56")
cmd(p, "INDX_BRIDGE_LOAD LANE=lane1")
check("another spool on the lane: in INDX after the load", sv.get("t0_spool") == 56, sv.get("t0_spool"))
check("... and shown in INDX_BRIDGE_STATUS", cmd(p, "INDX_BRIDGE_STATUS") is None and "spool 56" in p.gcode.info[-1], p.gcode.info[-1])
check("AFC tells Spoolman which spool feeds",
      [l for l in LOG if l.startswith("remote spoolman")][-1] == "remote spoolman_set_active_spool {'spool_id': 56}", [l for l in LOG if l.startswith("remote")])
cmd(p, "INDX_BRIDGE_UNLOAD LANE=lane1")
cmd(p, "LANE_UNLOAD LANE=lane1")
cmd(p, "INDX_BRIDGE_SYNC")
check("the spool ejected (AFC forgets its id): INDX's id is cleared too", not lane.spool_id and sv.get("t0_spool") == 0, (lane.spool_id, sv.get("t0_spool")))

# ---- the start with a spool AFC saved: INDX's id is not taken out and put back ----
saved = {"Turtle_1": {"lane1": {"spool_id": 56, "map": ["T0"]}}}
p, afc, indx, remap, b, f, lane = setup(units=saved, saved={"t0_spool": 56, "indx_bridge_spools": {0: 56}})
cmd(p, "INDX_BRIDGE_SYNC QUIET=1")       # the bridge's late check, after AFC's PREP
check("a restart with the same spool: INDX's id stays, nothing written on the way",
      p.objects["save_variables"].allVariables["t0_spool"] == 56 and p.spools_set == [], p.spools_set)

# ---- no Spoolman (Moonraker has no [spoolman]) ----
real_afc.Moonraker.server = None
p, afc, indx, remap, b, f, lane = setup()
sv = p.objects["save_variables"].allVariables
check("no Spoolman: AFC says so, the bridge starts without a warning", afc.spoolman is None and b.enabled and not b.warnings, (afc.spoolman, b.warnings))
rs = [cmd(p, c) for c in ("INDX_BRIDGE_LOAD LANE=lane1 TYPE=PLA", "INDX_BRIDGE_SYNC", "INDX_REMAP_PLAN", "INDX_BRIDGE_STATUS", "INDX_BRIDGE_UNLOAD LANE=lane1")]
check("no Spoolman: load, sync, print start, status and unload run, and nothing about spools is said or saved",
      rs == [None] * 5 and p.spools_set == [] and not any("_spool" in k for k in sv) and not any(re.search(r"spool \d|spool ids", m) for m in p.gcode.info),
      (rs, p.spools_set, sorted(sv), p.gcode.info))
p, afc, indx, remap, b, f, lane = setup(units=saved)
cmd(p, "INDX_REMAP_PLAN")
check("no Spoolman, an old id in AFC's saved lanes: INDX does not get it", int(lane.spool_id) == 56 and p.spools_set == [], (lane.spool_id, p.spools_set))
p, afc, indx, remap, b, f, lane = setup(units=saved, saved={"t0_spool": 56, "t1_spool": 7, "indx_bridge_spools": {0: 56}})
cmd(p, "INDX_BRIDGE_SYNC QUIET=1")       # the bridge's late check, after AFC's PREP
check("Spoolman taken away: the id the bridge gave INDX is cleared, one typed in INDX stays",
      p.objects["save_variables"].allVariables["t0_spool"] == 0 and p.objects["save_variables"].allVariables["t1_spool"] == 7, p.spools_set)
real_afc.Moonraker.server = "http://spoolman"

check("no error logged that nobody showed", not Errors.seen, Errors.seen)
check("nothing waited on its own G-code lock", no_deadlock(), [l for l in LOG if l.startswith("DEADLOCK")])
print("\nAFC %s, its own code: %s" % (afc_mod.AFC_VERSION, "all ok" if not FAILS else "%d FAILED: %s" % (len(FAILS), "; ".join(FAILS))))
sys.stdout.flush()
os._exit(1 if FAILS else 0)       # AFC's file writing threads would keep it running
