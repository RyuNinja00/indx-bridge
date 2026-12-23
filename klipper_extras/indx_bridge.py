# INDX Bridge (unofficial): a Box Turtle (or any AFC unit) feeding INDX
# tools, one lane per tool. Not made or supported by Bondtech or the AFC
# project. Until 0.3.0 it was called indx-afc (indx_afc.py, [indx_afc],
# INDX_AFC_* commands); the old names are gone.
#
# This file may be distributed under the terms of the GNU GPLv3 license,
# like Klipper, Kalico, AFC and INDX.
#
# Written against the INDX Suite public beta (suite-beta) and INDX v1.0-beta.15
# (beta.12.1, beta.11, beta.7, beta.6 and beta.5 work too), AFC v1.3.0 (DEV builds
# from 2026-11 work too) and current Kalico. tools/check_compat.py checks an install.
#
# INDX does every tool change, load and unload. AFC drives the lanes:
#
#   lane sync     Only the lane of the tool on the head is synced to the
#                 extruder, with its own buffer trimming it. Every other lane
#                 is unsynced and idle, so a parked tool never gets filament
#                 pushed into its gears (INDX would stop on that as a misload).
#   latch moves   The INDX extruder motor also drives the latch. This module
#                 registers with INDX as its tool manager ([indx_extension
#                 indx_bridge], macros/indx_bridge.cfg), and INDX then unsyncs every
#                 synced lane around each latch move and syncs it back.
#   load          LOAD_FILAMENT, and from beta.15 its inner _INDX_FIL_LOAD
#                 (INDX's own: the INDX page's Load, INDX_LOAD, INDX_LOAD_ALL,
#                 the setup's filament step, the menu) are wrapped: with
#                 the empty tool on the head, the lane first rams its filament
#                 to the tool's gears (its buffer is the sensor, AFC's
#                 pin_tool_start: buffer), is synced, and INDX's load runs.
#                 INDX_BRIDGE_LOAD does it in one command with AFC's material
#                 and color for the lane.
#   unload        INDX's unload pulls 65 mm out of the tool's gears as a latch
#                 move, during which INDX unsyncs the lane: the filament would
#                 be pushed back into a lane that stands still. _INDX_UNLOAD_PULL
#                 is wrapped: the pull runs in parts, the lane taking each part
#                 back, then the lane pulls the rest to its load sensor.
#   cold pull     INDX_COLD_PULL's pull back (_INDX_COLD_PULL_RUN, latch
#                 moves through _TC_LATCH_MOVE) runs in the same parts with
#                 the lane following; the lane is not taken home after, but
#                 the next load takes it home before it pushes.
#   tool changes  INDX's. AFC's CHANGE_TOOL / T<n>, TOOL_LOAD, TOOL_UNLOAD and
#                 LANE_UNLOAD (the Mainsail/Fluidd AFC panel too) are
#                 redirected, so AFC's single-extruder MMU sequences never run.
#   PAUSE/RESUME  AFC wraps both at its PREP with a Z hop and a position
#                 restore of its own. On INDX the pause park, the way back and
#                 the G-code offsets (per tool) are INDX's: the bridge leaves
#                 AFC's wrappers their bookkeeping and takes their moves out.
#   M104/M109     INDX's heat rules (INDX_SET_TEMP). AFC's own would heat the
#                 shared extruder for any T.
#   spools        AFC's spool id of each lane is written into INDX
#                 (INDX_SET_SPOOL) before INDX's print start reads the ids,
#                 so its print check knows the grams left. AFC still tells
#                 Spoolman which spool is in use (spoolman_link: off). Only
#                 with Spoolman set up in Moonraker: without it, nothing.
#   runout        The lanes' prep sensors are given to INDX's spool join
#                 ([indx_remap]), which INDX turns off for every tool manager:
#                 the bridge tells it this manager only feeds the tools. A
#                 partner tool takes over, or the print pauses. AFC's own
#                 infinite spool is never used (it swaps lanes into one
#                 extruder; here each lane feeds another tool).
#
#   [indx_bridge]
#   lanes: lane1, lane2, lane3, lane4   # the lane feeding dock 0, 1, 2, ...
#                                       # ("-" for a dock no lane feeds)
#
# Settings: [gcode_macro _INDX_BRIDGE] (macros/indx_bridge.cfg), on the INDX page
# under More, Settings, Extensions, or INDX_SETTING MACRO=_INDX_BRIDGE VAR=<name> VALUE=<value>.
#
# Commands: INDX_BRIDGE_STATUS, INDX_BRIDGE_CALIBRATE, INDX_BRIDGE_LOAD, INDX_BRIDGE_UNLOAD,
# INDX_BRIDGE_LOAD_ALL, INDX_BRIDGE_UNLOAD_ALL, INDX_BRIDGE_SYNC.

import inspect
import logging
import math
import re
import sys

VERSION = "0.3.15"
# INDX commands the bridge wraps only where that INDX has them (no warning
# when missing): _INDX_FIL_LOAD came with beta.15
OPTIONAL_WRAPS = ("_INDX_FIL_LOAD", "_INDX_COLD_PULL_RUN", "_TC_LATCH_MOVE", "INDX_REMAP_PLAN", "INDX_PREFLIGHT")
EMPTY = ("", "NONE", "None", "none", None)
DEFAULTS = {"ram_relief": 0.0, "unload_chunk": 8.0, "prime_test": False, "print_check": "warn",
            "load_type": "none", "spool_join": True, "spool_ids": True}
# INDX's CHANGE_TOOL and T<n> pass this to _INDX_CHANGE_TOOL (beta.11): the
# feedrate of the call is put back at the end, since a slicer may leave the F
# out of its next travel. Older betas ignore it.
KEEP_F = " KEEP_F=1"
# names before 0.3.0 (indx-afc), carried over once at the first start
OLD_SETTINGS_MACRO = "_INDX_AFC"
OLD_RAMMED_VAR = "indx_afc_rammed"
# INDX_BRIDGE_CALIBRATE
CAL_MAX = 3000.0           # mm: the longest path it tries by default
CAL_BACKOFF = 20.0         # mm: back off after the fast pass, then home again slowly
CAL_BACKOFF_TRIES = 3      # back off at most this many times for the switch to open
CAL_SPARE = 15.0           # mm: the ram's homing reaches this far past the measured point (see _calibrate)
NOZZLE_MAX_DEFAULT = 300.0                   # C: INDX's nozzle rating when nothing says otherwise
# A switch's state reaches Klipper's button code apart from the homing trigger
# on the same pin, and can come after it (AFC 1.3.5 waits and nudges the same)
SETTLE = 0.25              # s
NUDGE = 5.0                # mm the lane pushes on when the switch still reads open after that
NUDGES = 3
LATE_CHECKS = (0.0, 1.0, 3.0, 6.0, 12.0)     # s after klippy:ready: AFC's PREP runs at 2 s


class IndxBridge:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        names = [n.strip() for n in config.getlist("lanes")]
        self.dock_lane = {d: n for d, n in enumerate(names) if n and n not in ("-", "none")}
        self.lane_dock = {n: d for d, n in self.dock_lane.items()}
        if len(self.lane_dock) != len(self.dock_lane):
            raise config.error("[indx_bridge] lanes: a lane is listed twice")
        # v0.1 options: kept as the defaults when the settings macro is missing
        self.cfg_defaults = dict(DEFAULTS)
        self.cfg_defaults["ram_relief"] = config.getfloat("ram_relief_mm", 0.0, minval=0.0, maxval=10.0)
        lt = (config.get("load_type", "") or "").strip().upper()
        if lt:
            self.cfg_defaults["load_type"] = lt
        self.afc = self.api = self.remap = self.sv = None
        self.enums = None
        self.lanes = {}            # dock -> AFC lane object
        self.enabled = False       # INDX has this module as its tool manager: lanes may sync
        self.why_off = "Klipper is not ready yet"
        self.loading = None        # dock being loaded (its lane syncs before INDX records the filament)
        self.unloading = None      # dock INDX_BRIDGE_UNLOAD is unloading (it brings the lane home itself)
        self.pulled = None         # dock whose filament the unload pull took out of the gears
        self.rammed = set()        # docks whose lane is rammed to the gears, not fed yet
        self.in_load = False
        self.cold_pull = None      # dock in INDX's cold pull: its lane follows the pull back
        self.cold_pulled = 0.0     # mm the lane followed in that cold pull
        self.following_pull = False
        self.resume_temp = None    # (which pause, nozzle target) of a paused print: the target is put back after a paused load
        self.evt = {}              # prep sensor name -> time of its last runout event
        self.events_ok = False     # this Klipper sends filament:runout / filament:insert
        self.wired = {}            # dock -> sensor name given to INDX's spool join
        self.warnings = []
        self.orig = {}             # AFC methods this module replaced
        self.prev = {}             # gcode commands this module wrapped
        self.temp_fns = {}
        self.mine = {}             # command -> the handler gcode holds for this module
        self.ctx = []              # AFC's command context for the code running now (see _afc)
        # dock -> nozzle target at the feed: INDX's feed started and did not
        # finish (INDX_STOP, or not detected). INDX records the tool empty,
        # but its gears may hold the filament
        self.fed = {}
        # docks whose lane's filament may be anywhere between its load sensor
        # and the tool's gears: set before every push, pull and way home, and
        # cleared once a sensor (or a finished load) says where it is. So a
        # stop, an error or a restart in between leaves it set, and nothing
        # pushes the lane by dist_hub from there. The lane goes home first
        self.lost = set()
        self.ready = False
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("klippy:ready", self._ready_old_names)
        self.printer.register_event_handler("filament:runout", self._ev_sensor_runout)
        # tool_state: every change of INDX's active_tool, also the ones outside
        # a tool change (seated, released or forgotten by hand, a stopped park)
        for e, fn in (("after_pickup", self._ev_after_pickup), ("after_park", self._ev_after_park),
                      ("filament_state", self._ev_filament_state), ("stop", self._ev_reconcile),
                      ("tool_state", self._ev_reconcile),
                      ("boot", self._ev_boot), ("before_prime", self._ev_before_prime)):
            self.printer.register_event_handler("indx:" + e, self._in_event(fn))
        for cmd, fn, desc in (
                ("INDX_BRIDGE_STATUS", self.cmd_STATUS, "INDX Bridge: which lane feeds which tool, what is synced, the spool join, warnings"),
                ("INDX_BRIDGE_LOAD", self.cmd_LOAD, "INDX Bridge: load LANE= (or TOOL=) into its tool: pick it up, ram to the gears, LOAD_FILAMENT. TYPE= COLOR= optional (AFC's for the lane). In a paused print: the tool on the head only, then back to where the pause parked"),
                ("INDX_BRIDGE_UNLOAD", self.cmd_UNLOAD, "INDX Bridge: unload LANE= (or TOOL=): INDX_UNLOAD (the lane follows the pull), then the lane back to its load sensor"),
                ("INDX_BRIDGE_LOAD_ALL", self.cmd_LOAD_ALL, "INDX Bridge: load every lane that has filament into its empty tool, the reference tool last. TYPE= for lanes without a material in AFC"),
                ("INDX_BRIDGE_UNLOAD_ALL", self.cmd_UNLOAD_ALL, "INDX Bridge: unload every loaded tool a lane feeds"),
                ("INDX_BRIDGE_CALIBRATE", self.cmd_CALIBRATE, "INDX Bridge: measure LANE='s path (or LANE=ALL) from its load sensor to its tool's gears and save dist_hub (a little shorter, for AFC's ram). The tool must be empty. MAX= longest path to try (mm, 3000), SAVE=0 to only measure"),
                ("INDX_BRIDGE_SYNC", self.cmd_SYNC, "INDX Bridge: match AFC's loaded lane and syncs to the tool INDX has on the head (no moves), and check the bridge's commands. COLORS=1: AFC's lane colors into INDX"),
                ("_INDX_BRIDGE_LANE_HOME", self.cmd_LANE_HOME, "Inner - INDX Bridge: after an unload, TOOL='s lane back to its load sensor")):
            self.gcode.register_command(cmd, self._in_cmd(fn), desc=desc)

    # ---- startup ---------------------------------------------------------

    def _connect(self):
        self.afc = self.printer.lookup_object("AFC", None)
        if self.afc is None:
            raise self.printer.config_error("[indx_bridge] needs AFC: no [AFC] section is loaded")
        self.api = self.printer.lookup_object("indx_api", None)
        if self.api is None:
            raise self.printer.config_error("[indx_bridge] needs the INDX Suite (indx_api): install INDX with install.sh, not --macros-only")
        self.remap = self.printer.lookup_object("indx_remap", None)
        self.sv = self.printer.lookup_object("save_variables", None)
        # AFC's own tool change, load and unload: redirected (instance
        # attributes shadow the class methods; AFC's command handlers call
        # them through self, so its T<n> and panel buttons land here too)
        for name, fn in (("CHANGE_TOOL", self._afc_change_tool), ("TOOL_LOAD", self._afc_tool_load),
                         ("TOOL_UNLOAD", self._afc_tool_unload), ("LANE_UNLOAD", self._afc_lane_unload)):
            orig = getattr(self.afc, name, None)
            if orig is None:
                raise self.printer.config_error("[indx_bridge] this AFC has no %s: update AFC or this bridge" % name)
            self.orig[name] = orig
            setattr(self.afc, name, self._from_afc(fn, orig))
        # AFC's PAUSE and RESUME (it registers them at its PREP, 2 s after
        # the start, by these attributes): no Z hop and no position restore
        # of AFC's own. INDX parks and comes back itself; AFC's restore would
        # put back the G-code offsets of the tool that was on the head at the
        # pause, and INDX holds prints with the base PAUSE, behind AFC's back
        err = getattr(self.afc, "error", None)
        if err is not None and hasattr(err, "cmd_AFC_PAUSE") and hasattr(err, "cmd_AFC_RESUME"):
            self.orig["AFC_PAUSE"], self.orig["AFC_RESUME"] = err.cmd_AFC_PAUSE, err.cmd_AFC_RESUME
            err.cmd_AFC_PAUSE, err.cmd_AFC_RESUME = self._afc_pause, self._afc_resume
        else:
            self._warn("this AFC has no cmd_AFC_PAUSE / cmd_AFC_RESUME: its PAUSE and RESUME wrappers are left as they are (check a pause and resume before printing)")
        self._shim_remap()

    def _shim_remap(self):
        """INDX's tool mapping and spool join with this tool manager. INDX
        turns both off for any manager (beta.7: it also leaves every runout
        to the manager); this one only feeds the tools (it does not own T<n>)
        and lets INDX's spool join decide. Before klippy:ready, so INDX's own
        start sees it."""
        r = self.remap
        if r is None:
            return
        if hasattr(r, "_manager"):
            orig = r._manager

            def manager():
                m = orig()
                if m is not None and getattr(m, "name", "") == "indx_bridge" and not getattr(m, "owns_tool_commands", False) \
                        and self._setting("spool_join"):
                    return None
                return m
            r._manager = manager
        # beta.5: a runout that arrives while its tool is being picked up is
        # only mapped away after the change, and the tool prints on empty.
        # The join starts then instead.
        if hasattr(r, "_watch") and hasattr(r, "join_busy") and hasattr(r, "_start_join") and not self._remap_fixed():
            watch = r._watch

            def watched(eventtime):
                jb = r.join_busy
                ret = watch(eventtime)
                if jb is not None and r.join_busy is None:
                    frm, to = jb
                    try:
                        if r._active_tool() == frm and r._print_state() == "printing":
                            self.reactor.register_callback(lambda e: self._start_join(frm, to))
                    except Exception:
                        logging.exception("INDX Bridge: spool join after a tool change")
                return ret
            r._watch = watched

    def _remap_fixed(self):
        """INDX beta.7 and later: its spool join runs PAUSE and the join after
        the command (_runout(self, d) with no gcmd), decides a runout held
        during a tool change itself, and starts a queued join after
        _INDX_REMAP_JOINED. The bridge's beta.5/6 workarounds then stand aside."""
        fn = getattr(self.remap, "_runout", None)
        code = getattr(fn, "__code__", None)
        if code is None:
            return False
        return "gcmd" not in code.co_varnames[:code.co_argcount]

    def _start_join(self, frm, to):
        try:
            self.remap._start_join(frm, to)
        except Exception:
            logging.exception("INDX Bridge: spool join T%s to T%s", frm, to)

    def _ready(self):
        self.warnings = [w for w in self.warnings if w.startswith("this AFC has no cmd_AFC")]
        lanes = getattr(self.afc, "lanes", {}) or {}
        for d, n in self.dock_lane.items():
            lane = lanes.get(n)
            if lane is None:
                raise self.printer.config_error("[indx_bridge] lanes: AFC has no lane %s (its lanes: %s)" % (n, ", ".join(lanes) or "none"))
            self.lanes[d] = lane
        self.enums = _afc_enums(next(iter(self.lanes.values()), None))
        # lanes pushed to their tool before a restart, and not loaded since
        try:
            v = self._vars()
            saved = v.get("indx_bridge_rammed", v.get(OLD_RAMMED_VAR, [])) or []
            self.rammed = set(int(x) for x in saved if int(x) in self.lanes)
        except Exception:
            self.rammed = set()
        try:
            self.fed = dict((int(d), float(t)) for d, t in dict(self._vars().get("indx_bridge_fed") or {}).items() if int(d) in self.lanes)
        except Exception:
            self.fed = {}
        try:
            self.lost = set(int(x) for x in (self._vars().get("indx_bridge_lost") or []) if int(x) in self.lanes)
        except Exception:
            self.lost = set()
        no_heat = self._no_heat_tools()
        for d in sorted(self.lanes):
            if d in no_heat:
                raise self.printer.config_error(
                    "[indx_bridge] lanes: %s feeds T%d, but T%d is in INDX's no_heat_tools (a tool without a hotend "
                    "cannot take filament). Give that lane no tool (leave its place empty) or take T%d out of no_heat_tools."
                    % (self.dock_lane[d], d, d, d))
        for d, lane in self.lanes.items():
            self._wrap_lane(lane)
            self._check_lane(d, lane)
        self._check_afc()
        n_tools = self._tool_count()
        for d in self.lanes:
            if n_tools is not None and d >= n_tools:
                self._warn("lane %s is set for T%d, but INDX has %d docks" % (self.dock_lane[d], d, n_tools))
        m = getattr(self.api, "manager", None)
        if m is None or getattr(m, "name", "") != "indx_bridge":
            self.enabled = False
            self.why_off = ("INDX does not have indx_bridge as its tool manager%s (run this bridge's install.sh so "
                            "indx/ext/indx_bridge.cfg is included)" % ((": it is %s" % m.name) if m is not None else ""))
            self._warn("lanes will NOT be synced: " + self.why_off)
        else:
            self.enabled = True
            self.why_off = ""
        self.ready = True
        # After every module's klippy:ready (AFC renames M104/M109 in its
        # own, INDX registers CHANGE_TOOL in its own) and again after AFC's
        # PREP: this module's commands, the sensors, AFC matched to INDX
        now = self.reactor.monotonic()
        for dt in LATE_CHECKS:
            self.reactor.register_callback(self._late, now + dt)
        for w in self.warnings:
            self.gcode.respond_info("INDX Bridge ! " + w)

    # ---- names before 0.3.0 (indx-afc) -------------------------------------

    def _ready_old_names(self):
        # before INDX re-applies its saved page settings (0.5 s after ready)
        self.reactor.register_callback(self._carry_old_settings)

    def _carry_old_settings(self, eventtime):
        """The bridge's settings saved under indx-afc's macro name
        (indx_settings "_INDX_AFC.<var>") move to "_INDX_BRIDGE.<var>", once.
        Settings already saved under the new name win."""
        try:
            d = self._vars().get("indx_settings")
            if not isinstance(d, dict):
                return
            old = dict((k, v) for k, v in d.items() if str(k).split(".")[0] == OLD_SETTINGS_MACRO)
            if not old:
                return
            nd = dict((k, v) for k, v in d.items() if k not in old)
            moved = []
            for k, v in sorted(old.items()):
                nk = "_INDX_BRIDGE." + str(k).split(".", 1)[1]
                if nk not in nd:
                    nd[nk] = v
                    moved.append(nk)
            text = repr(nd)
            if '"' in text:
                logging.info("INDX Bridge: old settings not carried over (a value has a double quote): %s", text)
                return
            self.gcode.run_script('SAVE_VARIABLE VARIABLE=indx_settings VALUE="%s"' % text)
            # applied now too, in case INDX applied its settings first
            for nk in moved:
                var, v = nk.split(".", 1)[1], nd[nk]
                if self.printer.lookup_object("gcode_macro _INDX_BRIDGE", None) is None:
                    break
                val = "'\"%s\"'" % v if isinstance(v, str) else "'%r'" % (v,)
                self.gcode.run_script("SET_GCODE_VARIABLE MACRO=_INDX_BRIDGE VARIABLE=%s VALUE=%s" % (var, val))
            self.gcode.respond_info("INDX Bridge: %d setting%s carried over from indx-afc (%s)"
                                    % (len(moved), "" if len(moved) == 1 else "s",
                                       ", ".join(n.split(".", 1)[1] for n in moved) or "none new"))
        except Exception:
            logging.exception("INDX Bridge: carrying indx-afc's settings over")

    def _late(self, eventtime):
        try:
            self._install_commands()
            self._wire_sensors()
            # inside the G-code lock: AFC sets motor currents with gcode, and
            # Kalico refuses a script from a command outside the lock
            self.gcode.run_script("INDX_BRIDGE_SYNC QUIET=1")
        except Exception:
            logging.exception("INDX Bridge: start")

    def _from_afc(self, fn, orig):
        """A method of AFC's the bridge replaced: AFC v1.3.0 calls it with
        its command context (gcmd=, or by position where AFC's own method
        has gcmd there, as LANE_UNLOAD), which the bridge's code then runs in."""
        # gcmd's place among the arguments AFC can pass by position (not a
        # keyword-only gcmd, as TOOL_LOAD's)
        names = [n for n, p in _params(orig).items() if n != "self" and p.kind in (
            inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)]
        at = names.index("gcmd") if "gcmd" in names else None

        def handler(*a, **kw):
            ctx = kw.get("gcmd")
            if ctx is None and at is not None and len(a) > at:
                ctx = a[at]
            if ctx is not None:
                return self._with_ctx(ctx, fn, *a, **kw)
            return fn(*a, **kw)
        return handler

    def _wrap_lane(self, lane):
        if getattr(lane, "_indx_bridge_wrapped", False):
            return
        lane._indx_bridge_wrapped = True
        for name in ("_perform_pause_runout", "_perform_infinite_runout"):
            orig = getattr(lane, name, None)
            if orig is not None:
                # AFC v1.3.0 passes its command context (gcmd); older AFC nothing
                setattr(lane, name, (lambda *a, o=orig, n=name, l=lane, **kw: self._lane_runout(l, o, n, *a, **kw)))

    @staticmethod
    def _lane_map(lane):
        """AFC main keeps a lane's map as a string ("T0"), AFC DEV as a list
        (["T0"]): its T commands, as a list."""
        m = getattr(lane, "map", None)
        if m is None:
            return []
        if isinstance(m, str):
            return [x.strip() for x in m.split(",") if x.strip()]
        try:
            return [str(x).strip() for x in m]
        except TypeError:
            return [str(m)]

    def _maps_to(self, lane, d):
        return self._lane_map(lane) == ["T%d" % d]

    def _check_lane(self, d, lane):
        n = lane.name
        if getattr(lane, "hub", None) != "direct":
            self._warn("%s: set hub: direct in [AFC_stepper %s] (one lane, one tool, no shared hub; not direct_load)" % (n, n))
        if not self._maps_to(lane, d):
            self._warn("%s: set map: T%d in [AFC_stepper %s] (now %s): AFC then takes T%d over from INDX's macro and hands it to the bridge"
                       % (n, d, n, getattr(lane, "map", None), d))
        if getattr(lane, "buffer_obj", None) is None:
            self._warn("%s: no buffer (buffer: in [AFC_stepper %s]): no ram sensor and no speed trim for this lane; it cannot load" % (n, n))
        ext = getattr(lane, "extruder_obj", None)
        if ext is not None and getattr(ext, "tool_start", None) != "buffer":
            self._warn("[AFC_extruder %s]: set pin_tool_start: buffer (INDX tools have no toolhead sensor; the load rams to the gears)" % ext.name)
        if getattr(lane, "runout_lane", None):
            self._warn("%s: AFC infinite spool (SET_RUNOUT) is set; this bridge ignores it, INDX's spool join decides" % n)
        if getattr(getattr(lane, "unit_obj", None), "unload_on_runout", False):
            self._warn("%s's unit has unload_on_runout: True; set it False (an unload mid-print goes through INDX)" % n)

    def _check_afc(self):
        if not getattr(self.afc, "homing_enabled", True) or not getattr(self.afc, "home_to_tool", True):
            self._warn("[AFC] homing_enabled and home_to_tool must be True: the load rams the lane against the tool's gears until its buffer triggers")
        prep = self.printer.lookup_object("AFC_prep", None)
        if prep is not None and getattr(prep, "enable", False):
            self._warn("[AFC_prep] enable: True moves every lane 5 mm out and back at each Klipper start, also the lanes whose filament sits in a parked tool. The buffers take it; enable: False avoids it")

    def _warn(self, msg):
        if msg in self.warnings:
            return
        self.warnings.append(msg)
        logging.warning("INDX Bridge: %s", msg)

    # ---- wrapped gcode commands --------------------------------------------

    def _wrap_cmd(self, name, fn, desc):
        """Put fn(gcmd, previous handler) in front of an existing command.
        Checked again later: AFC and INDX register some at their own start."""
        handlers = getattr(self.gcode, "ready_gcode_handlers", {})
        cur = handlers.get(name)
        if cur is not None and cur is self.mine.get(name):
            return True
        prev = self.gcode.register_command(name, None)
        if prev is None:
            return False

        def handler(gcmd, p=prev):
            return self._with_ctx(gcmd, fn, gcmd, p)
        self.gcode.register_command(name, handler, desc=desc)
        # what gcode holds now (Kalico wraps a handler in its own parameter
        # parser): how a later check knows the command is still the bridge's
        self.mine[name] = handlers.get(name, handler)
        self.prev[name] = prev
        return True

    def _install_commands(self):
        # M104/M109: AFC's (registered in its klippy:ready) heat the shared
        # extruder for any T. INDX stepped aside (owns_temp_commands).
        for cmd, wait in (("M104", 0), ("M109", 1)):
            fn = self.temp_fns.get(cmd)
            if fn is None:
                fn = self.temp_fns[cmd] = (lambda gcmd, w=wait: self._with_ctx(gcmd, self._cmd_temp, gcmd, w))
            if getattr(self.gcode, "ready_gcode_handlers", {}).get(cmd) is not fn:
                self.gcode.register_command(cmd, None)
                self.gcode.register_command(cmd, fn, desc="INDX Bridge: nozzle temperature with INDX's heat rules (INDX_SET_TEMP); "
                                                          "a T for a tool that is not on the head is ignored")
        missing = []
        for name, fn, desc in (
                # AFC owns CHANGE_TOOL (LANE=): INDX's public form, TOOL=, still works
                ("CHANGE_TOOL", self._cmd_change_tool, "Change to TOOL=n (INDX), or AFC's CHANGE_TOOL LANE=<lane>: both end in INDX's tool change"),
                ("LOAD_FILAMENT", self._cmd_load_filament, "INDX's LOAD_FILAMENT; with a lane feeding TOOL=: the lane rams its filament to the gears first and follows the load (INDX Bridge). RAM=0 skips the ram, RAM=1 forces it"),
                # beta.15: INDX's own loads (INDX_LOAD, INDX_LOAD_ALL, the
                # setup's load, the cold pull, the LCD menu) call this inner
                # macro, no longer LOAD_FILAMENT, which is a thin alias of it
                # now. Wrapped the same way; inside the LOAD_FILAMENT wrapper
                # (in_load) it passes straight through, so there is one ram.
                ("_INDX_FIL_LOAD", self._cmd_load_filament, "Inner - LOAD_FILAMENT's load under INDX's own name (INDX_LOAD, INDX_LOAD_ALL, the menu); with a lane feeding TOOL=: the lane rams to the gears first and follows the load (INDX Bridge)"),
                # the cold pull: its pull (latch moves back) with the lane
                # following in parts, as the unload's; the latch move wrap
                # passes everything else straight on
                ("_INDX_COLD_PULL_RUN", self._cmd_cold_pull_run, "Inner - INDX_COLD_PULL once T is on the head; with a lane feeding T: the lane follows the pull back (INDX Bridge)"),
                ("_TC_LATCH_MOVE", self._cmd_latch_move, "Inner - latch move. In a cold pull of a lane-fed tool, a move back runs in parts with the lane following (INDX Bridge)"),
                # the two places INDX reads the tools' spool ids at a print start
                ("INDX_REMAP_PLAN", self._cmd_spools_first, "Inner - INDX_PRINT_START: match the file's slicer tools to the loaded tools before anything heats (INDX Bridge: AFC's spool ids into INDX first)"),
                ("INDX_PREFLIGHT", self._cmd_spools_first, "Check the file against the tools before the print heats (put it first in PRINT_START) (INDX Bridge: AFC's spool ids into INDX first)"),
                ("INDX_LOAD_FILAMENT", self._cmd_indx_load_filament, "INDX's feed to the melt zone and prime; in a bridge load the lane is synced to the extruder right before it (INDX Bridge)"),
                ("_INDX_UNLOAD_PULL", self._cmd_unload_pull, "Inner - INDX_UNLOAD's pull out of the gears; with a lane feeding the tool: in parts, the lane taking each back (INDX Bridge)"),
                ("INDX_RUNOUT", self._cmd_indx_runout, "A spool ran out in DOCK=<n> (PRESENT=1: loaded again): INDX's spool join, or a pause without a partner. Runs after this command (INDX Bridge: the stock one waits on its own G-code lock)"),
                ("_INDX_REMAP_JOINED", self._cmd_joined, "Inner - a spool join's change is back at the print point (INDX Bridge: a queued join starts after this command)")):
            if name in ("INDX_RUNOUT", "_INDX_REMAP_JOINED") and (self.remap is None or self._remap_fixed()):
                continue
            if not self._wrap_cmd(name, fn, desc) and name not in OPTIONAL_WRAPS:
                missing.append(name)
        for name in missing:
            self._warn("INDX has no %s command to wrap: this bridge was written for beta.15, check for an update (INDX_BRIDGE_STATUS)" % name)

    def _cmd_change_tool(self, gcmd, prev):
        p = gcmd.get_command_parameters()
        if "TOOL" in p and "LANE" not in p:
            # KEEP_F=1 last, as INDX's own CHANGE_TOOL: the print's feedrate
            # is put back after the change (beta.11; older betas ignore it)
            self.gcode.run_script_from_command(("_INDX_CHANGE_TOOL " + gcmd.get_raw_command_parameters()).strip() + KEEP_F)
            return
        return prev(gcmd)

    def _cmd_indx_runout(self, gcmd, prev):
        if gcmd.get_int("PRESENT", 0):
            return prev(gcmd)
        d = gcmd.get_int("DOCK", minval=0)
        gcmd.respond_info("INDX: T%d's spool ran out" % d)
        self.reactor.register_callback(lambda e: self._indx_runout(d))

    def _cmd_joined(self, gcmd, prev):
        r = self.remap
        nxt = getattr(r, "join_next", None)
        if not nxt:
            return prev(gcmd)
        # a second runout queued during the first join: INDX starts it with
        # run_script inside this command (its own G-code lock). After it.
        r.join_next = {}
        prev(gcmd)
        frm, to = nxt.get("from"), nxt.get("to")
        self.reactor.register_callback(lambda e: self._start_join(frm, to))

    # ---- settings and INDX state -------------------------------------------

    def _setting(self, name):
        m = self.printer.lookup_object("gcode_macro _INDX_BRIDGE", None)
        v = getattr(m, "variables", {}).get(name) if m is not None else None
        return self.cfg_defaults.get(name) if v is None else v

    def _macro_var(self, macro, name, default):
        m = self.printer.lookup_object("gcode_macro " + macro, None)
        v = getattr(m, "variables", {}).get(name) if m is not None else None
        return default if v is None else v

    def _set_rammed(self, d, on):
        """The docks whose lane is pushed to the tool but not loaded yet. Kept
        in save_variables (indx_bridge_rammed) too: after a restart the bridge
        must not push that lane again (AFC's push starts with a full speed
        move that does not watch the buffer)."""
        before = set(self.rammed)
        (self.rammed.add if on else self.rammed.discard)(d)
        if self.rammed != before and self.printer.lookup_object("save_variables", None) is not None:
            try:
                self.gcode.run_script_from_command("SAVE_VARIABLE VARIABLE=indx_bridge_rammed VALUE=[%s]" % ",".join(str(x) for x in sorted(self.rammed)))
            except Exception:
                logging.exception("INDX Bridge: could not save indx_bridge_rammed")

    def _set_fed(self, d, target):
        """INDX's feed into dock d's tool started (target: its nozzle
        target), or is settled (None: loaded, or pulled out again). Kept in
        save_variables too: the filament stays in the gears over a restart."""
        before = dict(self.fed)
        if target is None:
            self.fed.pop(d, None)
        else:
            self.fed[d] = round(float(target), 1)
        if self.fed != before and self.printer.lookup_object("save_variables", None) is not None:
            try:
                self.gcode.run_script_from_command("SAVE_VARIABLE VARIABLE=indx_bridge_fed VALUE=%s" % repr(self.fed).replace(" ", ""))
            except Exception:
                logging.exception("INDX Bridge: could not save indx_bridge_fed")

    def _set_lost(self, d, on):
        """Dock d's filament is somewhere in the tube (see lost). Kept in
        save_variables too: a restart does not bring it back."""
        before = set(self.lost)
        (self.lost.add if on else self.lost.discard)(d)
        if self.lost != before and self.printer.lookup_object("save_variables", None) is not None:
            try:
                self.gcode.run_script_from_command("SAVE_VARIABLE VARIABLE=indx_bridge_lost VALUE=[%s]" % ",".join(str(x) for x in sorted(self.lost)))
            except Exception:
                logging.exception("INDX Bridge: could not save indx_bridge_lost")

    def _settle(self):
        self.reactor.pause(self.reactor.monotonic() + SETTLE)

    def _advance_closed(self, lane, homed, nudge=False):
        """Is the buffer's advance switch closed? homed: AFC's homing move saw
        it close. It then may only not be reported yet: wait for it, and with
        nudge push on a little, as AFC's own load does from 1.3.5."""
        if lane.get_toolhead_pre_sensor_state():
            return True
        if not homed:
            return False
        self._settle()
        for _ in range(NUDGES if nudge else 0):
            if lane.get_toolhead_pre_sensor_state():
                break
            self._afc(lane.move_advanced, NUDGE, self.enums[0].SHORT)
            self._settle()
        return bool(lane.get_toolhead_pre_sensor_state())

    def _target(self):
        try:
            return float(self.printer.lookup_object("toolhead").get_extruder().get_heater()
                         .get_status(self.reactor.monotonic()).get("target", 0.0))
        except Exception:
            return 0.0

    def _load_stop(self, args):
        """INDX's INDX_STOP for loads (open beta, _INDX_LOAD_STOP): nothing
        on an INDX without it."""
        if self.printer.lookup_object("indx_load_stop", None) is not None:
            self.gcode.run_script_from_command("_INDX_LOAD_STOP " + args)

    def _vars(self):
        if self.sv is None:
            return {}
        return getattr(self.sv, "allVariables", {}) or {}

    def _status(self):
        try:
            return self.api.get_status(self.reactor.monotonic()) or {}
        except Exception:
            logging.exception("INDX Bridge: indx_api status")
            return {}

    def _active_tool(self):
        a = self._status().get("active_tool")
        return a if isinstance(a, int) else None

    def _indx_refuses(self, action, d):
        """INDX's own hint (printer.indx_api.screen.actions, API 1.2,
        beta.12.1) on whether it would run ACTION (load, unload) for tool d
        now: its one-sentence reason when not, else None. Read before the
        lane moves, so the bridge does not push filament into a tool INDX
        then refuses to load. Only a hint: INDX's command still decides.
        None on an older INDX (api_minor below 2) or when INDX has no hint.
        "A tool change is running" is left out: INDX reads it as a change
        marker plus Klipper busy, and Klipper is always busy here (this
        command), so a marker a failed change left would refuse wrongly."""
        st = self._status()
        try:
            if int(st.get("api_minor") or 0) < 2:
                return None
        except (TypeError, ValueError):
            return None
        try:
            a = ((st.get("screen") or {}).get("actions") or {}).get(action)
            if not a:
                return None
            whys = []
            if a.get("allowed") is False:
                whys.append((a.get("code"), a.get("why")))
            t = (a.get("tools") or {}).get(str(d)) or {}
            if t.get("allowed") is False:
                whys.append((t.get("code"), t.get("why")))
        except Exception:
            logging.exception("INDX Bridge: indx_api screen actions")
            return None
        for code, w in whys:
            w = str(w or "INDX gives no reason.")
            # API 1.3 (beta.15) names the reason by code; before it, its text
            if code == "changing" or (code is None and w.startswith("A tool change is running")):
                continue
            return w
        return None

    def _check_indx(self, action, d, gcmd=None):
        why = self._indx_refuses(action, d)
        if why:
            raise (gcmd or self.gcode).error("INDX Bridge: INDX would not %s T%d now: %s Nothing moved." % (action, d, why))

    def _skip_refused(self, action, docks, gcmd):
        """Load all and unload all: leave out the tools INDX would refuse,
        and say why, before any lane moves. All refused: an error."""
        keep, skip = [], []
        for d in docks:
            why = self._indx_refuses(action, d)
            (skip if why else keep).append((d, why))
        if skip:
            gcmd.respond_info("INDX Bridge: not %sing %s" % (action, "; ".join("T%d (%s)" % (d, w) for d, w in skip)))
        if not keep:
            raise gcmd.error("INDX Bridge: INDX would not %s any of these tools now. Nothing moved." % action)
        return [d for d, _ in keep]

    def _no_heat_tools(self):
        try:
            return set(int(t) for t in (self._status().get("no_heat_tools") or []))
        except (TypeError, ValueError):
            return set()

    def _nozzle_max(self):
        """INDX's nozzle rating, C: printer.indx_api (beta.6+), else
        _INDX_CONSTANTS, else INDX's default of 300."""
        for v in (self._status().get("nozzle_max_temp"), self._macro_var("_INDX_CONSTANTS", "nozzle_max_temp", None)):
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if v > 0:
                return v
        return NOZZLE_MAX_DEFAULT

    def _tool_count(self):
        try:
            return int(self._status().get("tool_count"))
        except (TypeError, ValueError):
            return None

    def _has_filament(self, d):
        return self._vars().get("t%d_material" % d) not in EMPTY

    def _print_state(self):
        ps = self.printer.lookup_object("print_stats", None)
        return ps.get_status(self.reactor.monotonic()).get("state") if ps is not None else None

    def _paused(self):
        pr = self.printer.lookup_object("pause_resume", None)
        return bool(pr.get_status(self.reactor.monotonic()).get("is_paused")) if pr is not None else False

    def _slicer_to_dock(self, k):
        # INDX's view of a slicer tool number (its tool mapping and spool
        # joins), the same view PRINT_TOOLCHANGE uses
        if self.remap is not None:
            try:
                return int(self.remap.slicer_to_dock(k))
            except Exception:
                logging.exception("INDX Bridge: slicer_to_dock")
        return k

    def _presets(self):
        # beta.7: printer.indx_api reports them; LOAD_FILAMENT's variable before
        names = self._status().get("filament_presets")
        if isinstance(names, (list, tuple)) and names:
            return [str(k).upper() for k in names]
        p = self._macro_var("LOAD_FILAMENT", "filament_presets", None)
        return [str(k).upper() for k in p] if isinstance(p, dict) and p else ["PLA", "PETG", "ABS", "ASA", "PA", "PC", "TPU"]

    # ---- lane sync ---------------------------------------------------------

    def _suspect(self, d):
        """INDX keeps this tool recorded on the head without proof (beta.6:
        a stopped park, "T<n> may still be on the head"; INDX's tools[n]
        state attention). It may be in its dock: its lane stays unsynced
        until a person says what is on the head."""
        tools = self._status().get("tools")
        try:
            return tools[d].get("state") == "attention"
        except (TypeError, IndexError, KeyError, AttributeError):
            return False

    def _desired_dock(self):
        act = self._active_tool()
        if act is None or act < 0 or act not in self.lanes:
            return None
        if self._suspect(act):
            return None
        if self.loading == act or self._has_filament(act):
            return act
        return None

    def _apply(self, d):
        """Make AFC agree: the lane of dock d tool-loaded and synced (d None:
        none). No moves. AFC's handle_activate_extruder unsyncs and idles every
        other lane and syncs, enables and buffers the loaded one."""
        f = self.afc.function
        want = self.lanes.get(d) if d is not None else None
        if want is not None and not self.enabled:
            want = None
        cur = f.get_current_lane_obj()
        if cur is want:
            if want is not None:
                self._sync_lane(want)
            else:
                for lane in self.lanes.values():
                    if getattr(lane, "_synced_to_extruder", False):
                        self._afc(lane.unsync_to_extruder)
            return
        if cur is not None:
            self._afc(cur.unsync_to_extruder)
            self._afc(cur.set_tool_unloaded, normal_toolchange=True)
            if cur.prep_state and cur.load_state:
                # still in its tool, parked: a loaded lane for AFC, not an empty one
                cur.status = self.enums[2].LOADED
        if want is not None:
            self._afc(want.set_tool_loaded, normal_toolchange=True)
        fn = f.handle_activate_extruder
        if _has_param(fn, "eventtime"):
            # AFC v1.3.0: (eventtime, gcmd), called with 0 by AFC itself
            self._afc(fn, 0)
        else:
            self._afc(fn)
        self.afc.save_vars()

    def _lane_follows(self, lane):
        """Is the lane's stepper on the extruder's motion queue (Klipper's
        own state, not AFC's record of it)? None: cannot tell."""
        try:
            drive = getattr(lane, "drive_stepper", None) or lane
            tq = self.printer.lookup_object("toolhead").get_extruder().get_trapq()
            return drive.extruder_stepper.stepper.get_trapq() == tq
        except Exception:
            return None

    def _sync_lane(self, lane):
        """Sync the lane to the extruder and make sure it took. AFC skips the
        sync when its own record says the lane is synced already; something
        that unsynced the stepper without AFC (a latch move whose sync back
        went elsewhere, for one) leaves that record wrong, and the lane would
        stand still while the extruder feeds. Returns False if the lane is
        still not on the extruder's motion queue."""
        # a synced lane whose motor is off follows nothing: AFC switches a
        # lane's motor off after many of its own moves
        lane.do_enable(True)
        self._afc(lane.sync_to_extruder)
        if self._lane_follows(lane) is False:
            drive = getattr(lane, "drive_stepper", None) or lane
            logging.info("INDX Bridge: %s was not on the extruder although AFC had it synced: syncing again", lane.name)
            for o in (drive, lane):
                if hasattr(o, "_synced_to_extruder"):
                    o._synced_to_extruder = None if not isinstance(getattr(o, "_synced_to_extruder"), bool) else False
            self._afc(lane.sync_to_extruder)
        return self._lane_follows(lane) is not False

    def _cmd_indx_load_filament(self, gcmd, prev):
        """INDX's feed until the filament reaches the melt zone: the lane of
        the tool being loaded must follow it. Synced (and checked) right here,
        whatever happened since the ram (a pickup, a latch move, an event)."""
        d = self.loading
        lane = self.lanes.get(d) if d is not None else None
        if lane is not None and self.enabled and self._active_tool() == d:
            self._apply(d)
            if not self._sync_lane(lane):
                raise gcmd.error("INDX Bridge: %s could not be synced to the extruder, so it would not follow T%d's load. "
                                 "Not feeding. Run INDX_BRIDGE_SYNC and try again; klippy.log has more" % (lane.name, d))
            gcmd.respond_info("INDX Bridge: %s follows T%d's load" % (lane.name, d))
            # until the load is through: a feed that stops part way leaves
            # the filament in gears INDX records as empty
            self._set_fed(d, self._target())
        return prev(gcmd)

    def _reconcile(self):
        if self.afc is None or not self.lanes or self.enums is None:
            return
        try:
            self._apply(self._desired_dock())
        except Exception:
            logging.exception("INDX Bridge: reconcile")
            self.gcode.respond_info("INDX Bridge ! could not match AFC's lanes to the tool on the head (klippy.log). Run INDX_BRIDGE_SYNC before extruding.")

    def _ev_after_pickup(self, p):
        try:
            d = int(float(p.get("TOOL", -1)))
        except (TypeError, ValueError):
            d = -1
        # raises on a failed sync: INDX then stops, rather than printing with
        # a lane that does not follow
        self._apply(d if (d in self.lanes and (self.loading == d or self._has_filament(d))) else None)

    def _ev_after_park(self, p):
        self._apply(None)

    def _ev_reconcile(self, p):
        # outside a change, or at its next fire point: INDX's state settled
        if getattr(self.api, "latch_depth", 0) > 0:
            # Inside a latch move. INDX beta.12.1 (API 1.1) sends one
            # tool_state when a command error ends a change, from inside
            # Klipper's error handling and before INDX syncs back what the
            # latch move unsynced: lanes matched now would be undone by that.
            # Match them once the failed command has unwound, under the G-code
            # lock (no G-code from this handler, as INDX asks).
            self.reactor.register_callback(lambda e: self._run_locked("INDX_BRIDGE_SYNC QUIET=1"))
            return
        self._reconcile()

    def _ev_boot(self, p):
        # INDX restored its saved state and settings (5 s after a restart)
        self._wire_sensors()
        self._reconcile()

    def _ev_filament_state(self, p):
        try:
            d = int(float(p.get("TOOL", -1)))
            loaded = int(float(p.get("LOADED", 1)))
        except (TypeError, ValueError):
            d, loaded = -1, 1
        if loaded:
            self._set_rammed(d, False)
        elif (self.enabled and d in self.lanes and self.lanes[d].load_state and d not in self.lost
              and d not in (self.pulled, self.unloading)):
            # recorded empty with no unload (INDX_SET_MATERIAL TYPE=NONE, the
            # INDX page): the lane's filament was at the tool and nobody
            # knows how far it was pulled out by hand
            self._set_lost(d, True)
            self.gcode.respond_info("INDX Bridge: T%d is recorded empty, so %s's filament may be anywhere in its tube: the next load "
                                    "takes the lane back to its load sensor first. If T%d's gears still hold the filament, "
                                    "INDX_UNLOAD TOOL=%d TEMP=<C> takes it out hot." % (d, self.lanes[d].name, d, d))
        self._reconcile()
        if not loaded and self.pulled == d and self.unloading != d:
            # INDX's own unload (its page, INDX_UNLOAD) pulled the filament
            # out of the gears: the lane takes the rest back when it is done
            self.reactor.register_callback(lambda e, d=d: self._run_locked("_INDX_BRIDGE_LANE_HOME TOOL=%d" % d))

    # ---- AFC's command context ---------------------------------------------
    #
    # AFC v1.3.0 (and DEV from bc914b1, AFC PR #912) passes the command
    # context through its methods (gcmd=) and runs its own G-code through it:
    # a real gcmd inside a command, "sub_command" inside an event fired from a
    # command (the G-code lock is held and cannot be let go), "callback" from
    # a timer or a sensor (the lock is not held: AFC takes it). Older AFC has
    # no such argument. self.ctx holds the context of the code running now.

    def _with_ctx(self, ctx, fn, *a, **kw):
        self.ctx.append(ctx)
        try:
            return fn(*a, **kw)
        finally:
            self.ctx.pop()

    def _in_cmd(self, fn):
        """A G-code command of the bridge's: its own gcmd is the context."""
        return lambda gcmd: self._with_ctx(gcmd, fn, gcmd)

    def _lock_held(self):
        m = getattr(self.gcode, "mutex", None)
        try:
            return bool(m.test()) if m is not None else True
        except Exception:
            return True

    def _in_event(self, fn):
        """An INDX event: sent from inside an INDX command (the lock held),
        or from a timer (not)."""
        def handler(*a, **kw):
            # inside an INDX command (also one the bridge started): AFC's
            # "sub_command", whatever command is further out
            return self._with_ctx("sub_command" if self._lock_held() else "callback", fn, *a, **kw)
        return handler

    def _afc_ctx(self):
        if self.ctx:
            return self.ctx[-1]
        return "sub_command" if self._lock_held() else "callback"

    def _afc(self, fn, *a, **kw):
        """Call an AFC method, with the command context where AFC requires one
        (gcmd= without a default: v1.3.0, DEV from bc914b1). An older AFC's
        optional gcmd expects a real command or nothing: left out, as before."""
        if "gcmd" not in kw and _takes_gcmd(fn):
            kw["gcmd"] = self._afc_ctx()
        return fn(*a, **kw)

    def _run_locked(self, script):
        try:
            self.gcode.run_script(script)
        except Exception:
            logging.exception("INDX Bridge: %s", script)

    # ---- spool ids -----------------------------------------------------------

    @staticmethod
    def _spool_id(v):
        """AFC keeps a lane's spool id as a number or as text, None or "" for none."""
        try:
            return max(int(v), 0)
        except (TypeError, ValueError):
            return 0

    def _lane_spool(self, lane):
        """The lane's spool id, 0 for none, and for any without Spoolman (AFC
        asks Moonraker at its PREP): an id kept from before says nothing then."""
        if getattr(self.afc, "spoolman", True) is None:
            return 0
        return self._spool_id(getattr(lane, "spool_id", None))

    def _sync_spools(self):
        """AFC's spool id of each lane into INDX (t<n>_spool), for its print
        check and the grams it shows. A lane without one clears only an id
        the bridge put there: one typed on the INDX page stays. Never stops
        what called it."""
        if not self._setting("spool_ids") or self.printer.lookup_object("gcode_macro INDX_SET_SPOOL", None) is None:
            return
        if not getattr(self.afc, "prep_done", True):
            return      # AFC has not read its lanes' spools, nor asked for Spoolman, yet
        try:
            v = self._vars()
            old = dict((int(d), self._spool_id(i)) for d, i in dict(v.get("indx_bridge_spools") or {}).items())
            sent = {}
            for d, lane in sorted(self.lanes.items()):
                sid, have = self._lane_spool(lane), self._spool_id(v.get("t%d_spool" % d))
                if sid:
                    sent[d] = sid
                elif not have or have != old.get(d):
                    continue
                if sid != have:
                    self.gcode.run_script_from_command("INDX_SET_SPOOL TOOL=%d ID=%d" % (d, sid))
            if sent != old:
                self.gcode.run_script_from_command("SAVE_VARIABLE VARIABLE=indx_bridge_spools VALUE=%s" % repr(sent).replace(" ", ""))
        except Exception:
            logging.exception("INDX Bridge: spool ids")
            self.gcode.respond_info("INDX Bridge ! could not give INDX the lanes' spool ids (klippy.log); its print check may use old ones")

    def _cmd_spools_first(self, gcmd, prev):
        self._sync_spools()
        return prev(gcmd)

    # ---- AFC redirects -----------------------------------------------------

    # AFC DEV passes more arguments than main (gcmd, load_to_gears,
    # restore_temp), some by position: every redirect takes *args, **kw
    def _afc_change_tool(self, cur_lane, purge_length=None, restore_pos=True, new_extruder_temp=None, *args, **kw):
        k = self.lane_dock.get(cur_lane.name)
        if k is None:
            raise self.gcode.error("INDX Bridge: %s feeds no INDX tool ([indx_bridge] lanes), not changing" % cur_lane.name)
        # as INDX's own T<n>: the slicer's number through INDX's tool map
        cmd = "_INDX_CHANGE_TOOL TOOL=%d" % self._slicer_to_dock(k)
        if new_extruder_temp is not None:
            cmd += " TEMP=%s" % new_extruder_temp
        self.gcode.run_script_from_command(cmd + KEEP_F)

    def _afc_tool_load(self, cur_lane, purge_length=None, set_start_time=False, *args, **kw):
        d = self.lane_dock.get(cur_lane.name)
        if d is None:
            self._afc(self.afc.error.AFC_error, "INDX Bridge: %s feeds no INDX tool, not loading" % cur_lane.name, pause=False)
            return False
        self._load(d)
        return True

    def _afc_tool_unload(self, cur_lane, set_start_time=True, force_unload=False, *args, **kw):
        d = self.lane_dock.get(cur_lane.name)
        if d is None:
            self._afc(self.afc.error.AFC_error, "INDX Bridge: %s feeds no INDX tool, not unloading" % cur_lane.name, pause=False)
            return False
        self._unload(d)
        return True

    def _afc_lane_unload(self, cur_lane, *args, **kw):
        d = self.lane_dock.get(cur_lane.name)
        if d is not None and (self._has_filament(d) or d in self.fed):
            self._afc(self.afc.error.AFC_error,
                "INDX Bridge: T%d still has %s's filament in it. Unload it first (INDX_BRIDGE_UNLOAD LANE=%s, or the "
                "Unload button): ejecting now would pull it out of a cold nozzle." % (d, cur_lane.name, cur_lane.name), pause=False)
            return
        if d in self.rammed or d in self.lost:
            # AFC brings the lane home first only when it has the filament
            # past the load sensor. Known as at the gears no more, whatever
            # becomes of the eject
            cur_lane.loaded_to_hub = True
            self._set_lost(d, True)
            self._set_rammed(d, False)
        ret = self.orig["LANE_UNLOAD"](cur_lane, *args, **kw)
        if d in self.lost:
            self._settle()
            if not cur_lane.raw_load_state:
                self._set_lost(d, False)      # out of the lane
        return ret

    def _afc_pause(self, gcmd):
        err = self.afc.error
        if not self._paused():
            self.resume_temp = None       # a new pause: the last one's target is not this one's
        self.gcode.run_script_from_command(("%s %s" % (err.AFC_RENAME_PAUSE_NAME, gcmd.get_raw_command_parameters())).strip())

    def _afc_resume(self, gcmd):
        err = self.afc.error
        self.afc.in_toolchange = False
        self.gcode.run_script_from_command(("%s %s" % (err.AFC_RENAME_RESUME_NAME, gcmd.get_raw_command_parameters())).strip())
        self.resume_temp = None
        try:
            err.reset_failure()
        except Exception:
            logging.exception("INDX Bridge: AFC reset_failure")

    # ---- load --------------------------------------------------------------

    def _cmd_load_filament(self, gcmd, prev):
        t = gcmd.get_int("TOOL", None)
        lane = self.lanes.get(t) if t is not None else None
        if lane is None or not self.enabled or self.in_load:
            return prev(gcmd)
        ram = gcmd.get_int("RAM", -1)
        if (ram == 1 and self._has_filament(t) and not gcmd.get_int("RELOAD", 0) and not gcmd.get_int("MEASURE", 0)
                and self.printer.lookup_object("indx_load_stop", None) is not None):
            # INDX (open beta) refuses a load into a tool with a material
            # recorded: let it, before the lane has pushed anything
            return prev(gcmd)
        if t in self.rammed and (not lane.load_state or t in self.lost):
            self._set_rammed(t, False)    # its filament is gone from the lane since, or was on the move at a stop
        need = (not self._has_filament(t)) and t not in self.rammed
        if need and not lane.load_state and ram != 1:
            gcmd.respond_info("INDX Bridge: %s has no filament at its load sensor: T%d loads as INDX does by hand (push the filament in to the gears)"
                              % (lane.name, t))
            need = False
        if ram == 1 or (ram != 0 and need):
            # LOAD_FILAMENT from INDX's page, a touch screen or a slicer: the
            # same checks before the lane moves
            self._check_indx("load", t, gcmd)
            self._check_fed(t)
            self._preflight(gcmd)
        self.in_load = True
        try:
            if ram == 1 or (ram != 0 and need):
                # INDX_STOP during the ram counts too: INDX itself arms only
                # once its own load starts. The ram still ends; nothing heats
                self._load_stop("ARM=%d" % t)
                self._pickup_and_ram(t)
                self._load_stop("CHECK=1 AT=pickup")
            # the lane follows the load from here: LOAD_FILAMENT's feed, prime
            # and tip shaping pull it along, its buffer trimming it
            self.loading = t
            if self._active_tool() == t:
                self._apply(t)
            prev(gcmd)
            self._set_rammed(t, False)
            self._set_fed(t, None)
            self._set_lost(t, False)
            self._sync_spools()
        finally:
            self.loading = None
            self.in_load = False
            self._reconcile()

    def _check_fed(self, d):
        """Never push a lane at gears that may still hold filament."""
        if d in self.fed:
            raise self.gcode.error("INDX Bridge: a load of T%d stopped part way, so its gears may still hold filament: "
                                   "INDX_BRIDGE_UNLOAD LANE=%s first (it takes it out hot). Nothing moved." % (d, self.lanes[d].name))

    def _preflight(self, gcmd):
        """What INDX's load refuses only once it runs, asked before the lane
        moves: no temperature to load at, one over the nozzle's rating, the
        nozzle camera on the bed. printer.indx_api's hints do not say these."""
        typ, temp = gcmd.get("TYPE", "").strip().upper(), gcmd.get("TEMP", None)
        if temp is None and typ not in self._presets():
            raise gcmd.error("INDX Bridge: %s, and no TEMP= is given, so INDX would refuse this load. Nothing moved."
                             % (("INDX has no filament preset for %s" % typ) if typ else "no TYPE="))
        if temp is not None and gcmd.get_float("TEMP") > self._nozzle_max():
            raise gcmd.error("INDX Bridge: TEMP=%s is over the INDX nozzle's rating of %.0f C. Nothing moved." % (temp, self._nozzle_max()))
        if (self._spool_id(self._vars().get("cam_on_bed")) == 1 and self._print_state() not in ("printing", "paused")
                and self.printer.lookup_object("gcode_macro _INDX_CAM_BED_CHECK", None) is not None):
            # INDX's own question, which stops here with its dialog
            self.gcode.run_script_from_command('_INDX_CAM_BED_CHECK WHAT="LOAD_FILAMENT" LOW=1 SPOT=0')

    def _pickup_and_ram(self, d):
        lane = self.lanes[d]
        SM, AA, ST, MW = self.enums
        if lane.buffer_obj is None or getattr(lane.extruder_obj, "tool_start", None) != "buffer":
            raise self.gcode.error("INDX Bridge: %s cannot ram: it needs its own buffer (buffer:) and pin_tool_start: buffer in [AFC_extruder]" % lane.name)
        if not getattr(self.afc, "homing_enabled", True) or not getattr(self.afc, "home_to_tool", True):
            raise self.gcode.error("INDX Bridge: %s cannot ram: [AFC] homing_enabled and home_to_tool must be True" % lane.name)
        # The filament somewhere in the tube: home first, before a G28 (it
        # would park this tool and pick it up again, with the filament maybe
        # at its gears) and before the switch check (a push that was stopped
        # leaves the buffer compressed, and the way home frees it)
        if lane.load_state and self._in_tube(d):
            self._find_home(d)
        if not lane.load_state:
            raise self.gcode.error("INDX Bridge: %s has no filament at its load sensor: insert the spool first" % lane.name)
        # The ram stops on the advance switch: closed before the lane has
        # pushed anything, AFC's homing "reaches" the gears at once and the
        # load would go on with the filament still in the tube
        if lane.get_toolhead_pre_sensor_state():
            raise self.gcode.error("INDX Bridge: %s's buffer shows its advance switch closed before the push, so the ram cannot tell "
                                   "when the filament reaches T%d's gears. The buffer is compressed (a snag or a stopped load can "
                                   "leave it so) or wired wrong: free its slide, check with QUERY_BUFFER, then load again. Nothing moved."
                                   % (lane.name, d))
        # 0. Everything homed before the push. INDX's tool change homes only X
        #    and Y now (open beta), and its load then runs a full G28: that
        #    would park this tool for the reference tool and pick it up again
        #    with the filament already at its gears, a misload
        homed_axes = str(self.printer.lookup_object("toolhead").get_status(self.reactor.monotonic()).get("homed_axes", ""))
        if not all(a in homed_axes for a in "xyz"):
            self.gcode.respond_info("INDX Bridge: homing first, so nothing has to home once the filament is at the gears")
            self.gcode.run_script_from_command("G28")
        # 1. The empty tool onto the head first: filament pushed into a docked
        #    tool's gears is a misload for INDX
        self._pickup_empty(d, "ramming")
        # 2. Ram the filament to the gears, the lane unsynced (nothing is
        #    synced: the tool is still empty)
        self._apply(None)
        self.gcode.respond_info("INDX Bridge: %s to T%d's gears (%.0f mm at most, until its buffer triggers)" % (lane.name, d, lane.dist_hub))
        lane.do_enable(True)
        self._set_lost(d, True)
        homed, moved, warn = self._afc(lane.unit_obj.load_then_home, lane, lane.dist_hub, AA.DYNAMIC, lane.get_toolhead_endstop())
        if warn == MW.ERROR:
            # AFC's homing move itself failed (AFC.log says why): another
            # homing move to bring the lane back would most likely fail too
            lane.do_enable(False)
            raise self.gcode.error(
                "INDX Bridge: AFC's homing move for %s failed during the push to T%d's gears (AFC.log, near 'Homing start "
                "endstop=', says why). The filament may be partly down the tube: INDX_BRIDGE_UNLOAD LANE=%s brings it back to the "
                "load sensor once AFC homes again (the next load does that first too), or LANE_UNLOAD LANE=%s takes it out of the "
                "lane. T%d is on the head, empty."
                % (lane.name, d, lane.name, lane.name, d))
        if not self._advance_closed(lane, homed, nudge=True):
            # the buffer never saw the ram (a snag, a gap at the tool's inlet,
            # dist_hub too short): the lane back to its load sensor, so the
            # filament is not left partway down the tube
            try:
                self._lane_home(d)
                back = "%s is back at its load sensor, ready to load again" % lane.name
            except Exception as e:
                lane.do_enable(False)
                back = ("bringing %s back to its load sensor failed too (%s): pull the filament back by hand, or eject it with "
                        "LANE_UNLOAD LANE=%s" % (lane.name, e, lane.name))
            raise self.gcode.error("INDX Bridge: %s did not reach T%d's gears (moved %.0f mm, the buffer did not see the ram); %s. "
                                   "Check the path (a snag at the tool's inlet, a tube not fully in its fitting) and dist_hub, "
                                   "then try again." % (lane.name, d, moved or 0.0, back))
        relief = float(self._setting("ram_relief") or 0.0)
        if relief > 0:
            self._afc(lane.move_advanced, -relief, SM.SHORT)
        lane.loaded_to_hub = True
        self._set_rammed(d, True)
        self._set_lost(d, False)

    def _pickup_empty(self, d, what):
        """The empty tool d onto the head (its gears hold still: what a ram
        stops against). Filament pushed into a docked tool's gears would be
        a misload for INDX."""
        if self._active_tool() != d:
            self.gcode.run_script_from_command("INDX_CHANGE_TOOL TOOL=%d RETURN=none" % d)
        self.printer.lookup_object("toolhead").wait_moves()
        if self._active_tool() != d:
            raise self.gcode.error("INDX Bridge: T%d is not on the head after the pickup; not %s" % (d, what))

    def _material(self, lane, given):
        """INDX's preset for a load: TYPE= as given, else AFC's material for
        the lane, else (no material at all) the Load material setting. "" when
        nothing says. A material INDX has no preset for is an error: the
        setting must not turn it into another one, at another temperature."""
        presets = self._presets()
        t = (given or "").strip().upper()
        m = "" if t else str(getattr(lane, "material", "") or "").strip().upper()
        if m and m not in EMPTY:
            # the longest preset first: "PA" must not take "PA-CF" from a "PA-CF" preset
            for p in sorted(presets, key=len, reverse=True):
                if m == p or (m.startswith(p) and not m[len(p):len(p) + 1].isalnum()):
                    t = p
                    break
            last = re.findall(r"[A-Z0-9]+", m)[-1:]
            if not t and last and last[0] in presets:
                t = last[0]               # SILK PLA, RAPID PETG
            if not t:
                raise self.gcode.error("INDX Bridge: AFC has %s in %s, which is not one of INDX's filament presets (%s). Give the one to load it as "
                                       "with TYPE=, or add a preset for it (INDX_FILAMENT_PRESET, or the INDX page's Settings). Nothing moved."
                                       % (m, lane.name, ", ".join(presets)))
        if not t:
            lt = str(self._setting("load_type") or "").strip().upper()
            t = lt if lt and lt != "NONE" else ""
        if t and t not in presets:
            raise self.gcode.error("INDX Bridge: %s is not one of INDX's filament presets (%s)" % (t, ", ".join(presets)))
        return t

    def _color(self, lane, given):
        c = (given or str(getattr(lane, "color", "") or "")).strip().lstrip("#").lower()[:6]
        return c if len(c) == 6 and all(ch in "0123456789abcdef" for ch in c) else ""

    def _gate(self, what, d):
        """Loads and unloads: never while printing; in a paused print only
        the tool on the head. Returns True for a paused print."""
        if not self.enabled:
            raise self.gcode.error("INDX Bridge: no %s, %s" % (what, self.why_off))
        st = self._print_state()
        paused = self._paused()
        if st == "printing" and not paused:
            raise self.gcode.error("INDX Bridge: no %s while printing. PAUSE first: a paused print can %s the tool on the head." % (what, what))
        if paused and self._active_tool() != d:
            a = self._active_tool()
            raise self.gcode.error("INDX Bridge: the print is paused with %s on the head: only that tool can %s now (T%d is parked)."
                                   % (("T%d" % a) if a is not None and a >= 0 else "no tool", what, d))
        return paused

    def _load(self, d, typ="", color=""):
        lane = self.lanes[d]
        paused = self._gate("load", d)
        self._check_indx("load", d)
        if self._has_filament(d):
            raise self.gcode.error("INDX Bridge: T%d already has filament (INDX records %s). Unload it first."
                                   % (d, self._vars().get("t%d_material" % d)))
        if not lane.load_state:
            raise self.gcode.error("INDX Bridge: %s has no filament at its load sensor: insert the spool first" % lane.name)
        t = self._material(lane, typ)
        if not t:
            raise self.gcode.error("INDX Bridge: which material is in %s? Give TYPE= (%s), set it on the spool in AFC, or set the Load material setting"
                                   % (lane.name, ", ".join(self._presets())))
        col = self._color(lane, color)
        self.gcode.respond_info("INDX Bridge: loading %s into T%d (%s%s)" % (lane.name, d, t, (", #" + col) if col else ""))
        cmd = "LOAD_FILAMENT TOOL=%d TYPE=%s" % (d, t)
        if col:
            cmd += " COLOR=%s" % col
        back = None
        if paused:
            # the print goes on from a full nozzle: no tip shaping retraction
            cmd += " TIP=0"
            back = self._pause_enter()
        self.gcode.run_script_from_command(cmd)      # the wrapped LOAD_FILAMENT: ram, sync, INDX's load
        self.afc.save_vars()
        if paused:
            self._pause_leave(back, reheat=True)
            self.gcode.respond_info("INDX Bridge: %s loaded into T%d. RESUME when the nozzle is back at temperature." % (lane.name, d))
            return
        self.gcode.respond_info("INDX Bridge: %s loaded into T%d" % (lane.name, d))
        if self._setting("prime_test") and self.printer.lookup_object("gcode_macro INDX_PRIME_TEST", None) is not None:
            self.gcode.respond_info("INDX Bridge: prime test of T%d (the flow check reads the extrusion force)" % d)
            self.gcode.run_script_from_command("INDX_PRIME_TEST")

    # ---- unload ------------------------------------------------------------

    def _cmd_unload_pull(self, gcmd, prev):
        t = gcmd.get_int("TOOL", self._active_tool() if self._active_tool() is not None else -1)
        lane = self.lanes.get(t)
        if lane is None or not self.enabled:
            return prev(gcmd)
        length = abs(float(self._macro_var("INDX_UNLOAD", "unload_length", 65.0)))
        speed = float(self._macro_var("INDX_UNLOAD", "unload_speed", 15.0))
        cur = self._macro_var("_INDX_CONSTANTS", "run_current", None)
        self._set_lost(t, True)
        self._set_rammed(t, False)    # no longer at the gears: the next load rams
        self._follow_pull(t, length, speed * 60.0, cur, "out of its gears")
        self.pulled = t
        self._set_fed(t, None)
        if not self._has_filament(t) and self.unloading != t:
            # an unload after a load that stopped part way: INDX has the tool
            # recorded empty already and sends no filament_state, so the lane
            # goes home from here (once this command is over)
            self.reactor.register_callback(lambda e: self._run_locked("_INDX_BRIDGE_LANE_HOME TOOL=%d" % t))

    def _follow_pull(self, t, length, feed, cur, what):
        """Pull T's filament LENGTH mm back with latch moves at FEED mm/min,
        its lane following. INDX unsyncs the lane for a latch move, and the
        tool's gears would push the filament back into a lane that stands
        still: in parts no longer than the buffer takes, the lane following
        each."""
        lane = self.lanes[t]
        SM = self.enums[0]
        chunk = min(max(float(self._setting("unload_chunk") or 8.0), 2.0), 20.0)
        n = max(1, int(math.ceil(length / chunk)))
        step = length / n
        self._afc(lane.unsync_to_extruder)
        lane.do_enable(True)
        self.gcode.respond_info("INDX Bridge: T%d %s, %.0f mm in %d parts, %s following" % (t, what, length, n, lane.name))
        self.following_pull = True
        try:
            for _ in range(n):
                self.gcode.run_script_from_command("_TC_LATCH_MOVE E=-%.3f F=%.0f%s" % (step, feed, (" I=%s" % cur) if cur is not None else ""))
                self._afc(lane.move_advanced, -step, SM.SHORT)
            self.gcode.run_script_from_command("M400")
        finally:
            self.following_pull = False

    def _cmd_cold_pull_run(self, gcmd, prev):
        t = gcmd.get_int("TOOL", None)
        if t not in self.lanes or not self.enabled:
            return prev(gcmd)
        self.cold_pull, self.cold_pulled = t, 0.0
        try:
            prev(gcmd)
        finally:
            back = self.cold_pulled
            self.cold_pull, self.cold_pulled = None, 0.0
            self._reconcile()
        if back > 0:
            lane = self.lanes[t]
            self._set_fed(t, None)
            gcmd.respond_info("INDX Bridge: %s followed the cold pull back %.0f mm: the plug is in the tube above T%d. "
                              "Take the tube off T%d to look at it, or INDX_BRIDGE_UNLOAD LANE=%s takes it back to the lane, as the next load does "
                              "before it pushes (a wide plug may catch)."
                              % (lane.name, back, t, t, lane.name))

    def _cmd_latch_move(self, gcmd, prev):
        t = self.cold_pull
        if t is None or self.following_pull or not self.enabled or self._active_tool() != t:
            return prev(gcmd)
        e = gcmd.get_float("E", 0.0)
        if e >= 0:
            return prev(gcmd)
        # INDX's cold pull: a quick break-free pull, then out of the gears
        self._set_lost(t, True)
        self._set_rammed(t, False)
        self._follow_pull(t, -e, gcmd.get_float("F", 1500.0), gcmd.get("I", None), "cold pull")
        self.cold_pulled += -e

    def _in_tube(self, d):
        """Is dock d's lane filament past its load sensor, nobody knows how
        far (asked before a push from the load sensor)? AFC's own mark
        counts too: set at the gears, cleared when the lane is home."""
        return d in self.lost or bool(getattr(self.lanes[d], "loaded_to_hub", False))

    def _find_home(self, d, distance=None):
        """distance: how far out it may be, where dist_hub may not say yet."""
        lane = self.lanes[d]
        self.gcode.respond_info("INDX Bridge: %s's filament is somewhere in its tube: back to its load sensor first" % lane.name)
        if distance is None:
            self._lane_home(d)
        else:
            self._cal_home(d, max(distance, lane.dist_hub), lane.dist_hub)

    def _lane_home(self, d):
        """The lane back to its load sensor, unsynced: after the filament is
        out of the tool's gears."""
        lane = self.lanes[d]
        SM, AA, ST, MW = self.enums
        if self.afc.function.get_current_lane_obj() is lane:
            self._apply(None)
        self._afc(lane.unsync_to_extruder)
        lane.do_enable(True)
        self._set_lost(d, True)
        self.pulled = None
        self._set_rammed(d, False)
        self._set_fed(d, None)
        # AFC gives no error when the sensor never opens, only homed False
        # (its warning is about the distance). A lane that slipped a little
        # gets there on a second go
        for _ in range(2):
            homed, _, warn = self._afc(lane.move_to, lane.dist_hub * -1, SM.LONG, assist_active=AA.DYNAMIC,
                                       endstop=lane.load_es, use_homing=self.afc.homing_enabled)
            if homed or warn == MW.ERROR:
                break
        if warn == MW.ERROR or not homed:
            lane.do_enable(False)
            raise self.gcode.error(
                "INDX Bridge: %s did not get back to its load sensor%s: its filament is still somewhere in the tube. Check that the "
                "lane turns and the filament moves (a snag, a slipping drive), then INDX_BRIDGE_UNLOAD LANE=%s tries again. "
                "A load does that first too."
                % (lane.name, " (AFC's homing move failed, AFC.log says why)" if warn == MW.ERROR else "", lane.name))
        self._settle()
        tries = 0
        while not lane.raw_load_state and lane.prep_state and tries < 5:
            tries += 1
            self._afc(lane.move_advanced, lane.short_move_dis, SM.SHORT)
            self._settle()
        self._set_lost(d, False)
        lane.loaded_to_hub = False
        lane.status = ST.LOADED if (lane.prep_state and lane.load_state) else ST.NONE
        self._afc(lane.unit_obj.lane_tool_unloaded, lane)
        lane.do_enable(False)
        self.afc.save_vars()

    def _unload(self, d):
        lane = self.lanes[d]
        paused = self._gate("unload", d)
        if self._has_filament(d):
            # an empty tool only has its lane go home: nothing for INDX to refuse
            self._check_indx("unload", d)
        back = self._pause_enter() if paused else None
        if self._has_filament(d) or d in self.fed:
            # INDX picks the tool up (its lane syncs at the pickup), shapes the
            # tip and pulls out of the gears (_INDX_UNLOAD_PULL, wrapped)
            self.unloading = d
            try:
                # recorded empty (a load that stopped): INDX does not know the
                # temperature, so the one it was fed at
                hot = "" if self._has_filament(d) or self.fed[d] <= 0 else " TEMP=%.0f" % self.fed[d]
                self.gcode.run_script_from_command("INDX_UNLOAD TOOL=%d CONFIRM=1%s" % (d, hot))
            finally:
                self.unloading = None
            self.printer.lookup_object("toolhead").wait_moves()
            if self._has_filament(d) or d in self.fed:
                raise self.gcode.error("INDX Bridge: INDX_UNLOAD did not finish for T%d (still loaded); %s stays where it is" % (d, lane.name))
        self._lane_home(d)
        if paused:
            self._pause_leave(back, reheat=False)
        self.gcode.respond_info("INDX Bridge: T%d unloaded, %s back at its load sensor%s" % (
            d, lane.name, "" if lane.prep_state else " (its spool is out: take the end out of the lane)"))

    # ---- a paused print ----------------------------------------------------

    def _pause_id(self):
        """Which pause of which print this is: the file, where in it the print
        stands (it does not move in a pause) and the tool on the head."""
        now = self.reactor.monotonic()
        sd, ps = self.printer.lookup_object("virtual_sdcard", None), self.printer.lookup_object("print_stats", None)
        return (ps.get_status(now).get("filename") if ps is not None else None,
                sd.get_status(now).get("file_position") if sd is not None else None, self._active_tool())

    def _pause_enter(self):
        gm = self.printer.lookup_object("gcode_move")
        pos = list(gm.get_status(self.reactor.monotonic()).get("gcode_position"))[:3]
        try:
            target = float(self.printer.lookup_object("toolhead").get_extruder().get_heater()
                           .get_status(self.reactor.monotonic()).get("target", 0.0))
        except Exception:
            target = 0.0
        # the first target of this pause is the print's: an unload before the
        # load has turned the heater off. One left from another pause (a print
        # cancelled in it, an INDX_RESUME) is not this print's
        pause = self._pause_id()
        if self.resume_temp is not None and self.resume_temp[0] != pause:
            self.resume_temp = None
        if target > 0 and self.resume_temp is None:
            self.resume_temp = (pause, target)
        return pos

    def _pause_leave(self, pos, reheat):
        """Back to where the pause parked the head, Z first, so RESUME finds
        it there: INDX's load and unload end over the purge lane."""
        if pos is not None:
            cfg = self.printer.lookup_object("toolhead").get_status(self.reactor.monotonic())
            f = min(float(cfg.get("max_velocity", 150.0) or 150.0), 150.0) * 60.0
            gm = self.printer.lookup_object("gcode_move")
            z = float(list(gm.get_status(self.reactor.monotonic()).get("gcode_position"))[2])
            lines = ["SAVE_GCODE_STATE NAME=_indx_bridge_pause", "G90"]
            if pos[2] > z:
                lines.append("G1 Z%.3f F900" % pos[2])
            lines += ["G1 X%.3f Y%.3f F%.0f" % (pos[0], pos[1], f), "G1 Z%.3f F900" % pos[2],
                      "RESTORE_GCODE_STATE NAME=_indx_bridge_pause"]
            self.gcode.run_script_from_command("\n".join(lines))
        if reheat and self.resume_temp:
            self.gcode.respond_info("INDX Bridge: nozzle back to the print's %.0f C" % self.resume_temp[1])
            self.gcode.run_script_from_command("INDX_SET_TEMP TARGET=%.1f WAIT=0 SRC=INDX_BRIDGE" % self.resume_temp[1])

    # ---- runout --------------------------------------------------------------

    def _wire_sensors(self):
        """The lanes' prep sensors as INDX's runout sensors ([indx_remap]
        runout_sensors: has the same effect): INDX hears their Klipper
        filament:runout / filament:insert events, and skips a partner whose
        spool is out. Only while INDX's spool join may run with the bridge."""
        r = self.remap
        if r is None or not hasattr(r, "sensors") or not hasattr(r, "dock_of"):
            return
        on = bool(self._setting("spool_join")) and self.enabled
        ok = None
        for d, lane in self.lanes.items():
            sensor = getattr(lane, "fila_prep", None)
            helper = getattr(sensor, "runout_helper", None)
            if helper is None:
                continue
            name = str(getattr(helper, "name", "") or "%s_prep" % lane.name)
            if ok is None:
                ok = _sends_events(helper)
            mine = self.wired.get(d) == name
            if on and ok:
                if r.sensors.get(d) is None or mine:
                    r.sensors[d] = helper
                    r.dock_of[name] = d
                    names = getattr(r, "sensor_names", None)
                    if isinstance(names, list):
                        while len(names) <= d:
                            names.append("")
                        names[d] = name
                    self.wired[d] = name
            elif mine:
                r.sensors.pop(d, None)
                r.dock_of.pop(name, None)
                names = getattr(r, "sensor_names", None)
                if isinstance(names, list) and d < len(names) and names[d] == name:
                    names[d] = ""
                self.wired.pop(d, None)
        if ok is not None:
            self.events_ok = ok
            if on and not ok:
                self._warn("this Klipper sends no filament:runout events (Kalico does): INDX's spool join cannot hear the lanes' sensors. "
                           "Only the lane in use reaches it, through AFC")

    def _ev_sensor_runout(self, eventtime, name):
        self.evt[name] = self.reactor.monotonic()

    def _join_ready(self):
        r = self.remap
        return (r is not None and bool(self._setting("spool_join")) and getattr(r, "state", "") == "ok"
                and getattr(r, "join_on", False) and hasattr(r, "_runout"))

    def _lane_runout(self, lane, orig, name, *a, **kw):
        """AFC calls this for a runout on the lane in use while printing
        (prep or load sensor, or weight). a/kw: what AFC passed (v1.3.0: its
        command context), handed on to AFC's own handler."""
        ctx = kw.get("gcmd", a[0] if a else None)
        if ctx is not None:
            return self._with_ctx(ctx, self._lane_runout_in, lane, orig, name, a, kw)
        return self._lane_runout_in(lane, orig, name, a, kw)

    def _lane_runout_in(self, lane, orig, name, a, kw):
        d = self.lane_dock.get(lane.name)
        if d is not None:
            seen = self.reactor.monotonic() - self.evt.get(self.wired.get(d), -1e9) < 5.0
            if self.wired.get(d) and seen:
                # INDX heard the sensor itself: its spool join switches tools,
                # or pauses the print without a partner
                return
            if self._join_ready():
                self.gcode.respond_info("INDX Bridge: %s (T%d) ran out: INDX's spool join decides" % (lane.name, d))
                self.reactor.register_callback(lambda e, d=d: self._indx_runout(d))
                return
            self.gcode.respond_info("INDX Bridge: %s (T%d) ran out. Paused: INDX_BRIDGE_UNLOAD LANE=%s, change the spool, INDX_BRIDGE_LOAD LANE=%s, then RESUME."
                                    % (lane.name, d, lane.name, lane.name))
        if name == "_perform_infinite_runout":
            # AFC's infinite spool unloads into a lane on the same extruder;
            # on INDX the next lane feeds another tool: pause instead
            orig = getattr(type(lane), "_perform_pause_runout").__get__(lane)
        return orig(*a, **kw)

    def _indx_runout(self, d):
        # From a reactor callback, outside the gcode lock: _runout runs PAUSE
        # or the join's gcode with run_script, which takes that lock
        try:
            self.remap._runout(d)
        except Exception:
            logging.exception("INDX Bridge: spool join for T%d", d)
            self.gcode.respond_info("INDX Bridge ! the spool join for T%d failed; pausing" % d)
            self._run_locked("PAUSE")

    # ---- print start ---------------------------------------------------------

    def _ev_before_prime(self, p):
        """INDX_PRINT_START, before anything heats: the lanes of this print.
        DOCKS are docks: INDX has put the file's tools through its map."""
        self.resume_temp = None
        self._wire_sensors()
        mode = str(self._setting("print_check") or "warn").lower()
        if mode == "off" or not self.enabled:
            return
        raw = str(p.get("DOCKS", "")).replace(" ", "")
        bad = []
        for part in [x for x in raw.split(",") if x != ""]:
            try:
                d = int(float(part))
            except ValueError:
                continue
            lane = self.lanes.get(d)
            if lane is None:
                continue
            if self._has_filament(d):
                if not lane.prep_state:
                    bad.append("T%d: %s's spool is out, about %.0f mm is left in its path" % (d, lane.name, lane.dist_hub))
            elif lane.load_state:
                bad.append("T%d is empty but %s has filament: INDX_BRIDGE_LOAD LANE=%s" % (d, lane.name, lane.name))
        if not bad:
            return
        msg = "; ".join(bad)
        if mode == "stop":
            raise self.gcode.error("INDX Bridge: the print start stopped: " + msg)
        self.gcode.respond_info("INDX Bridge ! " + msg)
        self._notify(msg)

    def _notify(self, msg, title="Box Turtle lanes"):
        """A notice on the INDX page (INDX's _INDX_NOTE), from inside a command."""
        if self.printer.lookup_object("gcode_macro _INDX_NOTE", None) is None:
            return
        try:
            self.gcode.run_script_from_command('_INDX_NOTE LEVEL=warn TITLE="%s" MSG="%s"'
                                               % (title, msg.replace('"', "'").replace(";", ",")))
        except Exception:
            logging.exception("INDX Bridge: notify")

    # ---- M104 / M109 ---------------------------------------------------------

    def _cmd_temp(self, gcmd, wait):
        name = "M109" if wait else "M104"
        p = gcmd.get_command_parameters()
        raw = str(p.get("S", "0")).strip() or "0"
        try:
            float(raw)
        except ValueError:
            raise gcmd.error("%s: S%s is not a temperature" % (name, raw))
        cap = self._nozzle_max()
        if float(raw) > cap:
            # INDX_SET_TEMP does not check INDX's nozzle rating (its tool
            # change and LOAD_FILAMENT do). Nothing is heated. In a print a
            # G-code error would end it, so the print pauses instead.
            msg = "%s S%s is over the INDX nozzle's rating of %.0f C: nothing heated" % (name, raw, cap)
            if self._print_state() == "printing":
                self.gcode.respond_info("INDX Bridge ! %s. The print pauses: fix the temperature in the slicer, "
                                        "then RESUME or cancel." % msg)
                self._notify("%s. The print paused." % msg, title="Nozzle temperature")
                self.gcode.run_script_from_command("PAUSE")
                return
            raise gcmd.error("INDX Bridge: %s." % msg)
        args = "TARGET=%s WAIT=%d SRC=%s" % (raw, wait, name)
        if "T" in p:
            try:
                k = int(float(p["T"]))
            except ValueError:
                raise gcmd.error("%s: T%s is not a tool number" % (name, p["T"]))
            # the slicer's number: INDX_SET_TEMP with SRC=M104/M109 maps it
            # through INDX's tool map itself (and knows two slicer tools on
            # one dock), as INDX's own M104 does
            args += " TOOL=%d" % k
        self.gcode.run_script_from_command("INDX_SET_TEMP " + args)

    # ---- commands --------------------------------------------------------------

    def _lane_arg(self, gcmd):
        n = gcmd.get("LANE", None)
        if n is not None:
            if n not in self.lane_dock:
                raise gcmd.error("INDX Bridge: %s feeds no INDX tool; [indx_bridge] lanes: %s" % (n, ", ".join(self.lane_dock)))
            return self.lane_dock[n]
        d = gcmd.get_int("TOOL", None)
        if d is None or d not in self.lanes:
            raise gcmd.error("INDX Bridge: give LANE= or TOOL= (tools with a lane: %s)" % ", ".join("T%d" % x for x in sorted(self.lanes)))
        return d

    def _order(self, docks):
        # the reference tool last, so it ends on the head (as INDX_LOAD_ALL)
        ref = self._vars().get("ref_tool", 0)
        return sorted(docks, key=lambda d: (d == ref, d))

    def cmd_LOAD(self, gcmd):
        self._load(self._lane_arg(gcmd), gcmd.get("TYPE", ""), gcmd.get("COLOR", ""))

    def cmd_UNLOAD(self, gcmd):
        self._unload(self._lane_arg(gcmd))

    def cmd_LOAD_ALL(self, gcmd):
        if self._print_state() == "printing" or self._paused():
            raise gcmd.error("INDX Bridge: no load of every lane during a print")
        typ = gcmd.get("TYPE", "")
        docks = [d for d, lane in self.lanes.items() if lane.load_state and not self._has_filament(d)]
        if not docks:
            gcmd.respond_info("INDX Bridge: nothing to load: every lane with filament already has it in its tool")
            return
        for d in docks:
            if not self._material(self.lanes[d], typ):
                raise gcmd.error("INDX Bridge: which material is in %s? Give TYPE= for the lanes without one in AFC. Nothing loaded." % self.lanes[d].name)
        docks = self._order(self._skip_refused("load", docks, gcmd))
        # one run for INDX_STOP, as INDX_LOAD_ALL: a stop that comes while one
        # tool's tip is formed ends it before the next tool, not never
        self._load_stop("ARM=%d CHAIN=1" % docks[0])
        for d in docks:
            self._load_stop("ARM=%d CHECK=1 AT=next" % d)
            self._load(d, typ)
        self._load_stop("CHAIN=0")

    def cmd_CALIBRATE(self, gcmd):
        if not self.enabled:
            raise gcmd.error("INDX Bridge: no calibration, %s" % self.why_off)
        if self._print_state() == "printing" or self._paused():
            raise gcmd.error("INDX Bridge: no calibration during a print")
        if self.printer.lookup_object("gcode_macro _INDX_STALL_HOLD", None) is not None:
            # INDX's setup moves wait out a long host stall (451bd89): so does this one
            self.gcode.run_script_from_command("_INDX_STALL_HOLD WHAT=INDX_BRIDGE_CALIBRATE")
        maxd = gcmd.get_float("MAX", CAL_MAX, minval=100., maxval=10000.)
        save = gcmd.get_int("SAVE", 1, minval=0, maxval=1)
        if str(gcmd.get("LANE", "")).strip().upper() == "ALL":
            docks, skipped = [], []
            for d in sorted(self.lanes):
                lane = self.lanes[d]
                if self._has_filament(d):
                    skipped.append("%s (T%d has filament: unload it first)" % (lane.name, d))
                elif d in self.fed or d in self.rammed:
                    skipped.append("%s (an unfinished load, its filament is at T%d: INDX_BRIDGE_UNLOAD LANE=%s first)" % (lane.name, d, lane.name))
                elif not lane.load_state:
                    skipped.append("%s (no filament at its load sensor)" % lane.name)
                else:
                    docks.append(d)
            if skipped:
                gcmd.respond_info("INDX Bridge: not calibrating " + "; ".join(skipped))
            if not docks:
                return
        else:
            docks = [self._lane_arg(gcmd)]
        lines = []
        try:
            for d in self._order(docks):
                lines.append(self._calibrate(d, maxd, save))
        finally:
            # a lane that fails does not hide what the ones before it saved
            if lines:
                gcmd.respond_info("INDX Bridge calibration:\n" + "\n".join(lines))

    def _calibrate(self, d, maxd, save):
        """Measures the lane's path to its tool's gears the way the ram finds
        them: the empty tool on the head, the lane homes toward the buffer's
        advance switch (fast, then back off and again slowly), the distance
        moved is the path plus what it takes to close the switch. The lane
        then goes back to its load sensor.

        dist_hub is saved shorter than measured, by the lane's
        homing_overshoot less CAL_SPARE (35 mm with AFC's 50). AFC's ram
        (load_then_home) first moves dist_hub - load_undershoot without
        watching the buffer, then homes for load_undershoot +
        homing_overshoot. Saved so, the blind part ends homing_overshoot -
        CAL_SPARE + load_undershoot (55 mm) before the point the switch
        closed, which leaves room for the filament the lane pushes after the
        tip meets the gears and before the switch closes; the homing still
        reaches CAL_SPARE past that point. A dist_hub longer than the path
        would drive the filament into the still gears at full speed."""
        lane = self.lanes[d]
        SM, AA, ST, MW = self.enums
        if lane.buffer_obj is None or getattr(lane.extruder_obj, "tool_start", None) != "buffer":
            raise self.gcode.error("INDX Bridge: %s cannot be calibrated: it needs its own buffer (buffer:) and pin_tool_start: buffer in [AFC_extruder]" % lane.name)
        if self._has_filament(d):
            raise self.gcode.error("INDX Bridge: T%d has filament (INDX records %s): INDX_BRIDGE_UNLOAD LANE=%s first"
                                   % (d, self._vars().get("t%d_material" % d), lane.name))
        if not lane.load_state:
            raise self.gcode.error("INDX Bridge: %s has no filament at its load sensor: insert the spool first" % lane.name)
        if d in self.rammed:
            raise self.gcode.error("INDX Bridge: %s's filament is already at T%d's gears (an unfinished load): INDX_BRIDGE_LOAD or INDX_BRIDGE_UNLOAD it first"
                                   % (lane.name, d))
        self._check_fed(d)
        if self._in_tube(d):
            # dist_hub is what this measures: it may not be known yet
            self._find_home(d, maxd)
        if lane.get_toolhead_pre_sensor_state():
            raise self.gcode.error("INDX Bridge: %s's buffer shows its advance switch closed before anything moved. "
                                   "At rest it must be open (QUERY_BUFFER, check the wiring)" % lane.name)
        self._pickup_empty(d, "calibrating")
        self._apply(None)
        self._afc(lane.unsync_to_extruder)
        lane.do_enable(True)
        endstop = lane.get_toolhead_endstop()
        old = lane.dist_hub
        self.gcode.respond_info("INDX Bridge: measuring %s to T%d's gears (up to %.0f mm, until its buffer triggers)" % (lane.name, d, maxd))
        try:
            # AFC's own calibration speed (its short-move speed): AFC never
            # homes to a buffer at its long-move speed
            cal_speed = getattr(SM, "CALIBRATION", SM.SHORT)
            self._set_lost(d, True)
            homed, fast, warn = self._afc(lane.move_to, maxd, cal_speed, endstop=endstop, assist_active=AA.DYNAMIC, use_homing=True)
            if warn == MW.ERROR:
                # AFC's homing move itself failed (it logs why in AFC.log). Do
                # not try another homing move to bring it back: it would most
                # likely fail the same way
                raise self.gcode.error(
                    "INDX Bridge: AFC's homing move for %s failed, so the calibration stopped (AFC.log, near 'Homing start endstop=', says why). "
                    "The filament may be partly down the tube: calibrating again brings it back first, once AFC homes again, or LANE_UNLOAD LANE=%s takes it out. "
                    "T%d is on the head, empty. dist_hub is unchanged." % (lane.name, lane.name, d))
            if not self._advance_closed(lane, homed):
                self._cal_home(d, (fast or maxd) + CAL_BACKOFF, old)
                raise self.gcode.error("INDX Bridge: %s did not reach T%d's gears within %.0f mm (the buffer's advance switch never closed). "
                                       "The lane is back at its load sensor. Check the path, or give a larger MAX=." % (lane.name, d, maxd))
            # back off until the switch opens, then home again slowly
            back = 0.0
            while lane.get_toolhead_pre_sensor_state() and back < CAL_BACKOFF * CAL_BACKOFF_TRIES:
                self._afc(lane.move_advanced, -CAL_BACKOFF, SM.SHORT)
                back += CAL_BACKOFF
                self._settle()
            if lane.get_toolhead_pre_sensor_state():
                self._cal_home(d, fast, old)
                raise self.gcode.error("INDX Bridge: %s's advance switch stayed closed after backing off %.0f mm: check the buffer" % (lane.name, back))
            homed, slow, warn = self._afc(lane.move_to, back + CAL_BACKOFF, SM.SHORT, endstop=endstop, use_homing=True)
            if warn == MW.ERROR or not self._advance_closed(lane, homed):
                self._cal_home(d, fast, old)
                raise self.gcode.error("INDX Bridge: %s's slow pass did not trigger the buffer again: check the buffer and try again" % lane.name)
        except Exception:
            lane.do_enable(False)
            raise
        measured = fast - back + slow
        short = max(float(getattr(lane, "homing_overshoot", None) or 50.0) - CAL_SPARE, 0.0)
        new = round(max(measured - short, 1.0), 1)
        self._cal_home(d, measured, new if save else old)
        line = "%s to T%d's gears: %.1f mm measured (fast pass %.1f, back %.0f, slow pass %.1f). dist_hub: %.1f (was %.1f)" % (
            lane.name, d, measured, fast, back, slow, new, old)
        if save:
            lane.dist_hub = new
            self.afc.function.ConfigRewrite(lane.fullname, "dist_hub", new, "\n" + line)
            line += ", saved"
        else:
            line += ", not saved (SAVE=0)"
        return line

    def _cal_home(self, d, distance, keep):
        """The lane back to its load sensor from `distance` mm out, then its
        dist_hub `keep`."""
        lane = self.lanes[d]
        lane.dist_hub = distance
        try:
            self._lane_home(d)
        finally:
            lane.dist_hub = keep

    def cmd_UNLOAD_ALL(self, gcmd):
        if self._print_state() == "printing" or self._paused():
            raise gcmd.error("INDX Bridge: no unload of every tool during a print")
        docks = [d for d in self.lanes if self._has_filament(d) or d in self.fed]
        if not docks:
            gcmd.respond_info("INDX Bridge: nothing to unload")
            return
        docks = self._skip_refused("unload", docks, gcmd)
        for d in self._order(docks):
            self._unload(d)

    def cmd_LANE_HOME(self, gcmd):
        d = gcmd.get_int("TOOL")
        if d not in self.lanes or self.pulled != d:
            return
        if self._has_filament(d):
            self.pulled = None
            return
        self._lane_home(d)
        gcmd.respond_info("INDX Bridge: %s pulled back to its load sensor: nothing to pull out of T%d by hand" % (self.lanes[d].name, d))

    def cmd_SYNC(self, gcmd):
        if not self.ready:
            return
        self._install_commands()
        self._wire_sensors()
        self._reconcile()
        self._sync_spools()
        if gcmd.get_int("COLORS", 0):
            for d, lane in sorted(self.lanes.items()):
                col = self._color(lane, "")
                mat = self._vars().get("t%d_material" % d)
                have = str(self._vars().get("t%d_color" % d) or "").lstrip("#").lower()
                if col and mat not in EMPTY and col != have:
                    # the temperature it was loaded at with it: INDX takes the
                    # preset's otherwise, or none, and unloads at that
                    try:
                        temp = int(float(self._vars().get("t%d_temp" % d) or 0))
                    except (TypeError, ValueError):
                        temp = 0
                    self.gcode.run_script_from_command("INDX_SET_MATERIAL TOOL=%d TYPE=%s COLOR=%s%s"
                                                       % (d, mat, col, " TEMP=%d" % temp if temp > 0 else ""))
                    gcmd.respond_info("INDX Bridge: T%d's color in INDX is now #%s (%s)" % (d, col, lane.name))
        if not gcmd.get_int("QUIET", 0):
            cur = self.afc.function.get_current_lane_obj()
            gcmd.respond_info("INDX Bridge: AFC's loaded lane is now %s" % (cur.name if cur else "none"))

    def _commands_state(self):
        h = getattr(self.gcode, "ready_gcode_handlers", {})
        bad = [c for c, fn in self.temp_fns.items() if h.get(c) is not fn]
        bad += [c for c in self.prev if h.get(c) is not self.mine.get(c)]
        err = getattr(self.afc, "error", None)
        if "AFC_PAUSE" in self.orig and getattr(err, "cmd_AFC_PAUSE", None) != self._afc_pause:
            bad.append("AFC's PAUSE")
        return bad

    def _join_text(self):
        r = self.remap
        if r is None:
            return "no [indx_remap] (INDX Suite): AFC pauses on a runout"
        if not self._setting("spool_join"):
            return "off (the Spool join setting): AFC pauses on a runout"
        if not getattr(r, "join_on", False):
            return "off in INDX (INDX_REMAP JOIN=1 turns it on): the print pauses on a runout"
        how = ("%d lane sensors given to INDX" % len(self.wired)) if self.wired else "through AFC for the lane in use"
        st = getattr(r, "state", "")
        return "INDX's, %s%s" % (how, "" if st == "ok" else "; it runs in prints started with INDX_PRINT_START")

    def cmd_STATUS(self, gcmd):
        act = self._active_tool()
        cur = self.afc.function.get_current_lane_obj() if self.afc else None
        lines = ["INDX Bridge %s: %s" % (VERSION, "on" if self.enabled else "OFF, " + self.why_off),
                 "tool on the head: %s; AFC's loaded lane: %s" % (("T%d" % act) if act is not None and act >= 0 else "none", cur.name if cur else "none"),
                 "spool join: " + self._join_text()]
        for d in sorted(self.lanes):
            lane = self.lanes[d]
            synced = bool(getattr(lane, "_synced_to_extruder", False))
            sid = self._lane_spool(lane)
            lines.append("  T%d <- %s: INDX %s; lane %s, prep %s, load %s%s%s%s%s"
                         % (d, lane.name, self._vars().get("t%d_material" % d) or "empty",
                            getattr(lane, "status", "?"), "yes" if lane.prep_state else "no",
                            "yes" if lane.load_state else "no", ", SYNCED" if synced else "",
                            ", spool %d" % sid if sid else "",
                            (", LOAD NOT FINISHED, T%d's gears may hold the filament (INDX_BRIDGE_UNLOAD LANE=%s takes it out)" % (d, lane.name)) if d in self.fed
                            else ", rammed to the gears" if d in self.rammed else "",
                            ", FILAMENT SOMEWHERE IN THE TUBE (INDX_BRIDGE_UNLOAD LANE=%s brings it back)" % lane.name if d in self.lost else ""))
        bad = self._commands_state() if self.ready else []
        if bad:
            lines.append("  ! not the bridge's any more: %s. Run INDX_BRIDGE_SYNC." % ", ".join(bad))
        for w in self.warnings:
            lines.append("  ! " + w)
        gcmd.respond_info("\n".join(lines))

    def get_status(self, eventtime):
        cur = None
        try:
            cur = self.afc.function.get_current_lane_obj() if self.afc is not None else None
        except Exception:
            pass
        return {"version": VERSION, "enabled": self.enabled, "why_off": self.why_off,
                "lanes": {str(d): n for d, n in self.dock_lane.items()},
                "synced_lane": cur.name if cur is not None else None,
                "spool_join": bool(self.wired) or self._join_ready(),
                "sensors": {str(d): n for d, n in self.wired.items()},
                "rammed": sorted(self.rammed), "fed": sorted(self.fed), "lost": sorted(self.lost), "warnings": list(self.warnings)}


_PARAMS = {}


def _params(fn):
    f = getattr(fn, "__func__", fn)
    r = _PARAMS.get(f)
    if r is None:
        try:
            r = dict(inspect.signature(f).parameters)
        except (TypeError, ValueError):
            r = {}
        _PARAMS[f] = r
    return r


def _has_param(fn, name):
    return name in _params(fn)


def _takes_gcmd(fn):
    """True for an AFC method that requires a command context (gcmd without a
    default: AFC v1.3.0 and DEV from bc914b1). An older AFC's gcmd, where it
    has one, is optional."""
    p = _params(fn).get("gcmd")
    return p is not None and p.default is inspect.Parameter.empty


def _sends_events(helper):
    """Does this Klipper's runout helper send filament:runout (Kalico does,
    mainline Klipper does not)? AFC replaces the instance's
    note_filament_present; the class still has the firmware's."""
    try:
        return "filament:runout" in inspect.getsource(type(helper))
    except Exception:
        return False


def _afc_enums(lane):
    """AFC's SpeedMode, AssistActive, AFCLaneState and AFCMoveWarning, from
    the module the lane's own AFCLane class came from (however it was loaded)."""
    mods = []
    for cls in (type(lane).__mro__ if lane is not None else ()):
        m = sys.modules.get(getattr(cls, "__module__", ""))
        if m is not None and m not in mods:
            mods.append(m)
    for name in ("extras.AFC_lane", "plugins.AFC_lane", "AFC_lane"):
        if name in sys.modules and sys.modules[name] not in mods:
            mods.append(sys.modules[name])
    for m in mods:
        try:
            return (m.SpeedMode, m.AssistActive, m.AFCLaneState, m.AFCMoveWarning)
        except AttributeError:
            continue
    raise ImportError("[indx_bridge] could not find AFC's SpeedMode / AssistActive / AFCLaneState / AFCMoveWarning (AFC_lane)")


def load_config(config):
    return IndxBridge(config)
