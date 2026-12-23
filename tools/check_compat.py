#!/usr/bin/env python3
# INDX Bridge: does this printer's INDX, AFC and Kalico still have the
# names the bridge uses? Reads source files only; changes nothing.
#   python3 tools/check_compat.py [--klipper <Kalico folder>] [--config ~/printer_data/config]
#   (without --klipper it finds Kalico as install.sh does)
# Run it after every INDX, AFC or Kalico update, before printing.
import argparse
import glob
import os
import re
import sys

def find_klipper():
    """The Klipper/Kalico folder, found as install.sh finds it: the running
    klipper (or kalico) service's folder, then ~/klipper, ~/kalico,
    ~/kalico-*. ~/klipper when none is found (the check then says what is
    missing there)."""
    import subprocess
    for svc in ("klipper", "kalico"):
        try:
            d = subprocess.run(["systemctl", "show", "-p", "WorkingDirectory", "--value", svc],
                               capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:
            d = ""
        if d and os.path.isdir(os.path.join(d, "klippy")):
            return d
    home = os.path.expanduser("~")
    for d in [os.path.join(home, "klipper"), os.path.join(home, "kalico")] + sorted(glob.glob(os.path.join(home, "kalico-*"))):
        if os.path.isdir(os.path.join(d, "klippy")):
            return d
    return os.path.join(home, "klipper")


p = argparse.ArgumentParser(description="Check the installed INDX, AFC and Kalico for every name the INDX Bridge uses.")
p.add_argument("--klipper", default=None, help="the Klipper/Kalico folder (default: found as install.sh finds it)")
p.add_argument("--config", default=os.path.expanduser("~/printer_data/config"), help="the printer's config folder")
p.add_argument("--bridge", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "klipper_extras", "indx_bridge.py"),
               help="the bridge module to check (default: this repository's)")
a = p.parse_args()
if a.klipper is None:
    a.klipper = find_klipper()
bad = warn = 0


def find(name):
    for sub in ("plugins", "extras"):
        f = os.path.join(a.klipper, "klippy", sub, name)
        if os.path.exists(f):
            return f
    return None


def read(f):
    try:
        with open(f, errors="replace") as h:
            return h.read()
    except OSError:
        return ""


def check(title, text, needles, fatal=True):
    global bad, warn
    missing = [n for n in needles if not re.search(n, text)]
    if not missing:
        print("  ok    %s" % title)
        return
    if fatal:
        bad += 1
    else:
        warn += 1
    print("  %s %s: not found: %s" % ("FAIL " if fatal else "warn ", title, ", ".join(missing)))


def src(name, fatal=True):
    global bad
    f = find(name)
    if f is None:
        if fatal:
            bad += 1
            print("  FAIL  %s is not installed in %s" % (name, a.klipper))
        return ""
    return read(f)


print("INDX Bridge check (%s)" % a.klipper)
t = src("indx_api.py")
if t:
    check("INDX tool manager and latch sync (indx_api.py)", t,
          [r"self\.manager\b", r"INDX_CHANGE_TOOL", r"def latch_release", r"def latch_restore", r"def hooked", r"M99104"])
    check("INDX tool on the head events and suspect state (indx_api.py)", t, [r'"tool_state"', r'"attention"'], fatal=False)
t = src("indx_extension.py")
if t:
    check("INDX extension settings (indx_extension.py)", t, [r"settings_macro", r"owns_temp_commands", r"owns_tool_commands"])
t = src("indx_remap.py")
if t:
    check("INDX spool join (indx_remap.py)", t,
          [r"def _manager\(self\)", r"def _runout\(self, d", r"def _start_join\(self, d, to\)", r"def slicer_to_dock",
           r"self\.sensors\b", r"self\.dock_of\b", r"self\.sensor_names\b", r"def cmd_JOINED", r"filament:runout"])
    check("INDX's print start reads the spool ids after INDX_REMAP_PLAN starts (indx_remap.py)", t, [r"INDX_REMAP_PLAN", r"t%d_spool"], fatal=False)
    check("INDX spool join, beta.5 queue (indx_remap.py)", t, [r"join_busy", r"join_next", r"def _watch"], fatal=False)
    if re.search(r"def _manager_owns_tools", t):
        print("  note  indx_remap.py has the feeder-manager change itself (patched or fixed upstream): the bridge's shim is idle")
    if re.search(r"Left to the tool manager", t):
        print("  note  INDX leaves runouts to a registered tool manager (beta.7+): the bridge keeps INDX's spool join deciding through _manager()")
t = src("AFC.py")
if t:
    check("AFC (AFC.py)", t, [r"def CHANGE_TOOL\(self, cur_lane", r"def TOOL_LOAD\(self, cur_lane", r"def TOOL_UNLOAD\(self, cur_lane",
                              r"def LANE_UNLOAD\(self, cur_lane", r"homing_enabled", r"def save_vars"])
t = src("AFC_lane.py")
if t:
    check("AFC lanes (AFC_lane.py)", t,
          [r"class SpeedMode", r"class AssistActive", r"class AFCLaneState", r"class AFCMoveWarning", r"def sync_to_extruder",
           r"def unsync_to_extruder", r"def set_tool_loaded", r"def set_tool_unloaded", r"def move_to\(", r"def move_advanced\(",
           r"def _perform_pause_runout", r"def _perform_infinite_runout", r"def get_toolhead_pre_sensor_state", r"def do_enable",
           r"fila_prep", r"self\.spool_id", r"dist_hub", r"loaded_to_hub", r"load_es", r"homing_overshoot", r"def get_toolhead_endstop"])
# Kalico (PR #1052) made gcmd a required argument of manual_home. An AFC
# that does not pass it fails every homing move: loads, the ram, unloads,
# INDX_BRIDGE_CALIBRATE ("Error occurred when trying to home to ...").
hm = read(os.path.join(a.klipper, "klippy", "extras", "homing.py"))
st = src("AFC_stepper.py", fatal=False)
if st:
    m = re.search(r"def manual_home\(([^)]*)\)", hm)
    if m and re.search(r"\bgcmd\b", m.group(1)) and "=" not in m.group(1).split("gcmd")[1].split(",")[0]:
        if "manual_home_requires_gcmd" in st or re.search(r"manual_home\([^)]*gcmd", st):
            print("  ok    AFC passes gcmd to Kalico's manual_home")
        else:
            bad += 1
            print("  FAIL  AFC's homing moves call manual_home without gcmd, which this Kalico requires: every AFC homing move "
                  "fails (\"Error occurred when trying to home to ...\"). Update AFC to v1.3.0 or newer, which has the fix")
# Klipper f7e0207c4 changed cartesian_stepper_alloc from one axis letter to
# three coefficients. An AFC that still calls it the old way stops Klipper at
# start (every lane motor is set up with it). AFC v1.3.0 handles both. Kalico
# had not taken the change as of December 2026: this catches it the day it
# does, before the restart.
ch = read(os.path.join(a.klipper, "klippy", "chelper", "__init__.py"))
if st and ch:
    m = re.search(r"cartesian_stepper_alloc\(([^)]*)\)", ch)
    if m and m.group(1).count(",") >= 2:
        if "cartesian_stepper_alloc(b'x')" in st.replace('"', "'") and "_alloc_x_stepper_kinematics" not in st:
            bad += 1
            print("  FAIL  This Klipper sets up stepper motion the new way (cartesian_stepper_alloc with three "
                  "coefficients) and this AFC only knows the old one: Klipper will not start with it. Update AFC "
                  "to v1.3.0 or newer before restarting")
        else:
            print("  ok    AFC sets up its lane motors the way this Klipper expects (cartesian_stepper_alloc)")
t = src("AFC.py", fatal=False)
v = re.search(r"^AFC_VERSION\s*=\s*[\"']([^\"']+)", t or "", re.M)
if v:
    print("  note  AFC %s" % v.group(1))
t = src("AFC_error.py")
if t:
    check("AFC pause and resume (AFC_error.py)", t, [r"def cmd_AFC_PAUSE", r"def cmd_AFC_RESUME", r"AFC_RENAME_PAUSE_NAME",
                                                     r"AFC_RENAME_RESUME_NAME", r"def reset_failure"])
t = src("AFC_functions.py")
if t:
    check("AFC functions (AFC_functions.py)", t, [r"def get_current_lane_obj", r"def handle_activate_extruder", r"def ConfigRewrite\(self, "])
t = "".join(read(f) for f in glob.glob(os.path.join(a.klipper, "klippy", "extras", "AFC_*.py")) + glob.glob(os.path.join(a.klipper, "klippy", "plugins", "AFC_*.py")))
if t:
    check("AFC units (load_then_home)", t, [r"def load_then_home\(self, "])

# The arguments AFC requires on each method the bridge calls, against what
# the bridge passes (positional count, keyword names). A required argument
# the bridge does not pass stops Klipper with "missing ... argument" the
# first time that call runs (AFC v1.3.0 added gcmd to several, bridge 0.3.9
# passes it). Only the classes a Box Turtle uses (not ACE, CFS, Toolchanger).
BRIDGE_CALLS = {
    # method: (files, positional args passed, keyword args passed)
    "move_to": (("AFC_lane.py", "AFC_stepper.py"), 2, {"endstop", "assist_active", "use_homing", "gcmd"}),
    "move_advanced": (("AFC_lane.py", "AFC_stepper.py"), 2, {"gcmd"}),
    "sync_to_extruder": (("AFC_lane.py", "AFC_stepper.py"), 0, {"gcmd"}),
    "unsync_to_extruder": (("AFC_lane.py", "AFC_stepper.py"), 0, {"gcmd"}),
    "do_enable": (("AFC_lane.py", "AFC_stepper.py"), 1, set()),
    "set_tool_loaded": (("AFC_lane.py",), 0, {"normal_toolchange", "gcmd"}),
    "set_tool_unloaded": (("AFC_lane.py",), 0, {"normal_toolchange", "gcmd"}),
    "get_toolhead_endstop": (("AFC_lane.py", "AFC_stepper.py"), 0, set()),
    "get_toolhead_pre_sensor_state": (("AFC_lane.py", "AFC_stepper.py"), 0, set()),
    "load_then_home": (("AFC_unit.py",), 4, {"gcmd"}),
    "lane_tool_unloaded": (("AFC_unit.py",), 1, {"gcmd"}),
    "AFC_error": (("AFC_error.py",), 1, {"pause", "gcmd"}),
    "handle_activate_extruder": (("AFC_functions.py",), 1, {"gcmd"}),   # 1: eventtime, where AFC has it
    "get_current_lane_obj": (("AFC_functions.py",), 0, set()),
    "ConfigRewrite": (("AFC_functions.py",), 4, set()),
}
import ast
asts = {}
args_bad = 0
for meth, (files, npos, kws) in sorted(BRIDGE_CALLS.items()):
    found = False
    for fn in files:
        f = find(fn)
        if f is None:
            continue
        if f not in asts:
            try:
                asts[f] = ast.parse(read(f))
            except SyntaxError:
                asts[f] = None
        tree = asts[f]
        if tree is None:
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.FunctionDef) and node.name == meth):
                continue
            found = True
            args = node.args
            pos = [x.arg for x in args.posonlyargs + args.args][1:]          # without self
            npos_def = len(args.defaults)
            required_pos = pos[:len(pos) - npos_def] if npos_def else pos
            required_kwonly = [x.arg for x, d in zip(args.kwonlyargs, args.kw_defaults) if d is None]
            missing = [x for i, x in enumerate(pos) if x in required_pos and i >= npos and x not in kws]
            missing += [x for x in required_kwonly if x not in kws]
            if missing:
                bad += 1
                args_bad += 1
                print("  FAIL  AFC's %s (%s) requires %s, which this bridge does not pass: update the bridge"
                      % (meth, fn, ", ".join(missing)))
    if not found:
        warn += 1
        print("  warn  AFC's %s not found in %s" % (meth, " or ".join(files)))
if not args_bad:
    print("  ok    AFC requires no argument the bridge does not pass (%d methods it calls)" % len(BRIDGE_CALLS))

# Not only the table above: every method of a Box Turtle's AFC classes that
# requires a command context (gcmd, no default) must reach AFC through the
# bridge's _afc(), which passes one. A direct call (lane.set_tool_loaded())
# stops Klipper the first time it runs. Read from the bridge's own source, so
# a call added later is checked too.
bridge_src = read(a.bridge)
direct = set(re.findall(r"\.([A-Za-z_][A-Za-z0-9_]*)\(", bridge_src))
routed = set(re.findall(r"_afc\([A-Za-z_][A-Za-z0-9_.]*\.([A-Za-z_][A-Za-z0-9_]*)", bridge_src))
needs_ctx = {}
for fn in ("AFC_lane.py", "AFC_stepper.py", "AFC_unit.py", "AFC_functions.py", "AFC_error.py"):
    f = find(fn)
    if f is None:
        continue
    if f not in asts:
        try:
            asts[f] = ast.parse(read(f))
        except SyntaxError:
            asts[f] = None
    if asts[f] is None:
        continue
    for node in ast.walk(asts[f]):
        if isinstance(node, ast.FunctionDef):
            args = node.args
            pos = args.posonlyargs + args.args
            req = [x.arg for x in pos[:len(pos) - len(args.defaults)]]
            req += [x.arg for x, d in zip(args.kwonlyargs, args.kw_defaults) if d is None]
            if "gcmd" in req:
                needs_ctx.setdefault(node.name, fn)
if bridge_src and needs_ctx:
    called = sorted(n for n in needs_ctx if n in direct and n not in routed)
    if called:
        for n in called:
            bad += 1
            print("  FAIL  AFC's %s (%s) requires a command context (gcmd) and the bridge calls it directly: update the bridge"
                  % (n, needs_ctx[n]))
    else:
        print("  ok    the bridge passes a command context to every AFC method that requires one (%d in this AFC)"
              % len(needs_ctx))
t = read(os.path.join(a.klipper, "klippy", "extras", "filament_switch_sensor.py"))
check("Klipper sends filament:runout (Kalico does; INDX's spool join hears the lanes' sensors with it)", t, [r"filament:runout"], fatal=False)
t = read(os.path.join(a.klipper, "klippy", "gcode.py"))
check("Klipper gcode (gcode.py)", t, [r"def run_script_from_command", r"ready_gcode_handlers"])

macros = "".join(read(f) for f in glob.glob(os.path.join(a.config, "indx", "*.cfg")))
if not macros:
    warn += 1
    print("  warn  no INDX macros in %s/indx: not checked" % a.config)
else:
    check("INDX macros", macros,
          [r"\[gcode_macro LOAD_FILAMENT\]", r"\[gcode_macro _INDX_UNLOAD_PULL\]", r"\[gcode_macro _TC_LATCH_MOVE\]",
           r"\[gcode_macro INDX_UNLOAD\]", r"\[gcode_macro _INDX_CHANGE_TOOL\]",
           r"\[gcode_macro INDX_SET_TEMP\]", r"\[gcode_macro INDX_SET_MATERIAL\]", r"variable_unload_length", r"filament_presets"])
    check("INDX's record of a tool's spool (INDX_SET_SPOOL; without it the lanes' spool ids stay out of INDX)", macros,
          [r"\[gcode_macro INDX_SET_SPOOL\]"], fatal=False)
    check("INDX beta.5+ extras (prime test, notes)", macros, [r"\[gcode_macro INDX_PRIME_TEST\]", r"\[gcode_macro _INDX_NOTE\]"], fatal=False)
    if re.search(r"\[gcode_macro _INDX_FIL_LOAD\]", macros):
        print("  note  INDX's own loads call _INDX_FIL_LOAD, LOAD_FILAMENT is an alias (beta.15+): the bridge wraps both")
    if "KEEP_F" in macros:
        print("  note  INDX's tool change puts the print's feedrate back (KEEP_F, beta.11+): the bridge passes it on")
    check("INDX latch moves that unsync the lanes (_TC_LATCH_MOVE, SG_HOME_E)", macros,
          [r"_INDX_LATCH_SYNC MODE=release", r"_INDX_LATCH_SYNC MODE=restore"])
    m = re.search(r"\[gcode_macro _INDX_UNLOAD_PULL\](.*?)\n\[", macros, re.S)
    if m and "_TC_LATCH_MOVE" not in m.group(1):
        warn += 1
        print("  warn  _INDX_UNLOAD_PULL no longer uses _TC_LATCH_MOVE: read it, the bridge replaces it for lane-fed tools")
if not os.path.exists(os.path.join(a.config, "indx", "ext", "indx_bridge.cfg")):
    warn += 1
    print("  warn  %s/indx/ext/indx_bridge.cfg is missing: run install.sh" % a.config)

print("%s (%d failed, %d warnings)" % ("Do NOT print with the bridge until the failed lines are sorted. Each says what to do; a name the bridge uses that is gone means waiting for a bridge update (or going back to the INDX or AFC you had)" if bad else
                                       "The names the bridge uses are all there" if not warn else "Usable; read the warnings", bad, warn))
sys.exit(1 if bad else 0)
