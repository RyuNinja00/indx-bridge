# The stand-ins for Kalico's gcode, reactor and printer, AFC and INDX that the
# bridge's tests run against (test_indx_bridge.py; test_real_afc.py takes the
# Kalico and INDX ones and AFC's own code). What they follow: the head of
# test_indx_bridge.py.
import os
import sys
import types
from enum import Enum

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "klipper_extras"))

# INDX_BRIDGE_TEST_AFC=1.3: the AFC fakes take AFC v1.3.0's signatures (AFC
# PR #912, DEV from bc914b1): a command context (gcmd=) is required on
# move_to, move_advanced, sync/unsync_to_extruder, load_then_home,
# lane_tool_unloaded and AFC_error, and AFC passes one to the methods the
# bridge replaces. Unset: an older AFC with no such argument. Without the
# variable this file runs itself again with it, so both are tested.
NEW_AFC = os.environ.get("INDX_BRIDGE_TEST_AFC") == "1.3"
CTX = []        # (AFC method, the context the bridge passed): "gcmd", "sub_command", "callback"


def afc_kw(gcode):
    """How AFC v1.3.0 calls a method the bridge replaced: with its context
    (here a command's, the lock held as in a command)."""
    return {"gcmd": Gcmd(gcode, "AFC_TEST")} if NEW_AFC else {}


def afc_ctx(gcode, method, gcmd):
    """AFC v1.3.0's run_script with this context, at this moment: a real gcmd
    or "sub_command" needs the G-code lock held (Kalico refuses
    run_script_from_command without it), "callback" takes the lock (inside a
    command it never returns)."""
    if isinstance(gcmd, Gcmd):
        kind = "gcmd"
    elif gcmd in ("sub_command", "callback", "force_acquire"):
        kind = gcmd
    else:
        raise TypeError("%s: gcmd=%r is not a command context" % (method, gcmd))
    CTX.append((method, kind))
    if kind in ("gcmd", "sub_command") and not gcode.locked:
        raise GError("%s: run_script_from_command requires the G-code mutex (gcmd=%s outside the lock)" % (method, kind))
    if kind in ("callback", "force_acquire") and gcode.locked:
        LOG.append("DEADLOCK %s gcmd=%s" % (method, kind))
        raise Deadlock("%s gcmd=%s inside the lock" % (method, kind))


class SpeedMode(Enum):
    NONE = None
    LONG = 1
    SHORT = 2
    HUB = 3
    NIGHT = 4
    CALIBRATION = 5


class AssistActive(Enum):
    YES = 1
    NO = 2
    DYNAMIC = 3


class AFCLaneState(str, Enum):
    NONE = "None"
    LOADED = "Loaded"
    TOOLED = "Tooled"


class AFCMoveWarning(Enum):
    NONE = 0
    WARN = 1
    ERROR = 2


# under a name the bridge does not guess: it must find the enums through the
# lane's own class
afc_mod = types.ModuleType("somewhere.AFC_lane_mod")
afc_mod.SpeedMode, afc_mod.AssistActive, afc_mod.AFCLaneState, afc_mod.AFCMoveWarning = SpeedMode, AssistActive, AFCLaneState, AFCMoveWarning
sys.modules["somewhere.AFC_lane_mod"] = afc_mod

import indx_bridge  # noqa: E402

ALL_LOG = []     # every LOG line of the run (LOG is cleared between tests)


class _Log(list):
    def append(self, x):
        ALL_LOG.append(x)
        list.append(self, x)


LOG = _Log()
NODEF = object()


class GError(Exception):
    pass


class Deadlock(BaseException):
    """run_script inside a command: on the printer this never returns."""


class Reactor:
    NEVER = 9e15

    def __init__(self):
        self.cbs = []
        self.timers = []
        self.now = 100.0

    def monotonic(self):
        return self.now

    def register_callback(self, cb, waketime=None):
        self.cbs.append(cb)

    def register_timer(self, cb, waketime=None):
        self.timers.append(cb)

    def pause(self, until):
        self.now = max(self.now, until)
        return self.now

    def run(self):
        n = 0
        while self.cbs:
            n += 1
            assert n < 200, "callbacks never settle"
            self.cbs.pop(0)(self.now)

    def tick(self):
        for t in list(self.timers):
            t(self.now)
        self.run()


class Gcmd:
    error = GError

    def __init__(self, gcode, line):
        self.gcode, self.line = gcode, line
        w = line.split()
        self.name = w[0].upper()
        self.raw = line[len(w[0]):].strip()
        if len(self.name) > 1 and self.name[0] in "MG" and self.name[1:].isdigit():
            self.params = {x[0].upper(): x[1:] for x in w[1:]}
        else:
            # as Klipper/Kalico parse extended commands: shlex, quotes taken off
            import shlex
            self.params = {x.split("=", 1)[0].upper(): x.split("=", 1)[1] for x in shlex.split(self.raw) if "=" in x}

    def get_command_parameters(self):
        return dict(self.params)

    def get_raw_command_parameters(self):
        return self.raw

    def get(self, k, default=NODEF, **kw):
        if k in self.params:
            return self.params[k]
        if default is NODEF:
            raise GError("missing %s" % k)
        return default

    def get_int(self, k, default=NODEF, **kw):
        v = self.get(k, default)
        return v if v is None or v is default else int(v)

    def get_float(self, k, default=NODEF, **kw):
        v = self.get(k, default)
        return v if v is None or v is default else float(v)

    def respond_info(self, msg):
        self.gcode.respond_info(msg)


class Gcode:
    error = GError

    def __init__(self, printer):
        self.p = printer
        self.ready_gcode_handlers = {}
        self.info = []
        self.locked = 0
        gc = self

        class _Mutex:
            def test(m):
                return gc.locked > 0
        self.mutex = _Mutex()

    def register_command(self, name, fn, desc=None):
        if fn is None:
            return self.ready_gcode_handlers.pop(name, None)
        if name in self.ready_gcode_handlers:
            raise Exception("gcode command %s already registered" % name)
        if name[0] in "MG" and name[1:].isdigit():
            self.ready_gcode_handlers[name] = fn
        else:
            self.ready_gcode_handlers[name] = lambda gcmd, f=fn: f(gcmd)     # Kalico's extended-params wrapper

    def respond_info(self, msg):
        self.info.append(msg)
        LOG.append("say " + msg)

    def _lines(self, script):
        for line in [l.strip() for l in script.split("\n") if l.strip()]:
            LOG.append("run " + line)
            g = Gcmd(self, line)
            h = self.ready_gcode_handlers.get(g.name)
            if h is not None:
                h(g)

    def run_script(self, script):
        if self.locked:
            LOG.append("DEADLOCK " + script)
            raise Deadlock(script)
        self.locked += 1
        try:
            self._lines(script)
        finally:
            self.locked -= 1

    def run_script_from_command(self, script):
        if not self.locked:
            raise GError("run_script_from_command requires the G-code mutex")
        self._lines(script)

    def cmd(self, line):
        """A command from the console or the file."""
        self.run_script(line)


class Heater:
    def __init__(self):
        self.target = 0.0

    def get_status(self, t):
        return {"target": self.target}


class Extruder:
    def __init__(self):
        self.heater = Heater()

    def get_heater(self):
        return self.heater

    def get_trapq(self):
        return "extruder_trapq"


class Toolhead:
    homed = "xyz"

    def __init__(self):
        self.ext = Extruder()

    def wait_moves(self):
        pass

    def get_extruder(self):
        return self.ext

    def get_status(self, t):
        return {"max_velocity": 300.0, "homed_axes": self.homed}


class GcodeMove:
    def __init__(self):
        self.pos = [10.0, 20.0, 5.0, 0.0]

    def get_status(self, t):
        return {"gcode_position": list(self.pos), "absolute_coordinates": True, "absolute_extrude": False, "speed": 50.0}


class SaveVars:
    def __init__(self):
        self.allVariables = {"ref_tool": 0}


class Stats:
    def __init__(self):
        self.state = "standby"

    def get_status(self, t):
        return {"state": self.state, "filename": ""}


class PauseResume:
    def __init__(self):
        self.is_paused = False

    def get_status(self, t):
        return {"is_paused": self.is_paused}


class Macro:
    def __init__(self, **v):
        self.variables = v

    def get_status(self, t):
        return dict(self.variables)


class Printer:
    config_error = Exception
    state_message = "Printer is ready"

    def __init__(self):
        self.reactor = Reactor()
        self.gcode = Gcode(self)
        self.handlers = {}
        self.objects = {"gcode": self.gcode, "toolhead": Toolhead(), "save_variables": SaveVars(), "print_stats": Stats(),
                        "pause_resume": PauseResume(), "gcode_move": GcodeMove()}

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def lookup_objects(self, module=None):
        return [(n, o) for n, o in self.objects.items() if module is None or n == module or n.startswith(module + " ")]

    def register_event_handler(self, e, fn):
        self.handlers.setdefault(e, []).append(fn)

    def send_event(self, e, *a):
        for fn in list(self.handlers.get(e, [])):
            fn(*a)


class Config:
    def __init__(self, printer, opts):
        self.p, self.o = printer, opts
        self.error = Exception

    def get_printer(self):
        return self.p

    def getlist(self, k):
        return [x for x in self.o[k].split(",")]

    def getfloat(self, k, d=None, minval=None, maxval=None):
        return float(self.o.get(k, d))

    def getboolean(self, k, d=None):
        return bool(self.o.get(k, d))

    def get(self, k, d=None):
        return self.o.get(k, d)


# ---- AFC fakes ------------------------------------------------------------

class Ext:
    def __init__(self):
        self.name = "extruder"
        self.tool_start = "buffer"
        self.lane_loaded = None


class Unit:
    unload_on_runout = False

    def __init__(self):
        self.ram_ok = True

    if NEW_AFC:
        def load_then_home(self, lane, dist, assist, endstop, gcmd):
            afc_ctx(lane.printer.gcode, "load_then_home", gcmd)
            return self._load_then_home(lane, dist, assist, endstop, gcmd=gcmd)

        def lane_tool_unloaded(self, lane, gcmd):
            afc_ctx(lane.printer.gcode, "lane_tool_unloaded", gcmd)
    else:
        def load_then_home(self, lane, dist, assist, endstop):
            return self._load_then_home(lane, dist, assist, endstop)

        def lane_tool_unloaded(self, lane):
            pass

    def _load_then_home(self, lane, dist, assist, endstop, **ctx):
        LOG.append("ram %s %.0f %s kl_synced=%s" % (lane.name, dist, endstop, lane.kl_synced))
        if lane.path is not None:
            # AFC's load_then_home: dist - load_undershoot (20) without watching
            # the buffer, then a homing move for the rest
            blind = dist - 20.0
            lane.blind_past_gears = max(0.0, lane.tip + blind - lane.path)
            lane.tip += blind
            return lane.move_to(20.0, SpeedMode.SHORT, endstop=endstop, use_homing=True, **ctx)
        lane.rammed = self.ram_ok
        return (self.ram_ok, dist, AFCMoveWarning.NONE if self.ram_ok else AFCMoveWarning.ERROR)


class RunoutHelper:
    """Kalico's: note_filament_present sends filament:runout / filament:insert."""
    def __init__(self, printer, name):
        self.printer, self.name = printer, name
        self.filament_present, self.sensor_enabled, self.runout_pause = True, True, False
        self.mute = False

    def note_filament_present(self, eventtime, is_filament_present=None):
        if is_filament_present == self.filament_present:
            return
        self.filament_present = is_filament_present
        if self.mute:
            return                      # inside Kalico's event delay
        self.printer.send_event("filament:insert" if is_filament_present else "filament:runout", eventtime, self.name)


class Sensor:
    def __init__(self, printer, name):
        self.runout_helper = RunoutHelper(printer, name)


class BaseLane:
    pass


BaseLane.__module__ = "somewhere.AFC_lane_mod"


class Lane(BaseLane):
    def __init__(self, afc, printer, name, map_, ext):
        self.afc, self.printer, self.name, self.map, self.extruder_obj = afc, printer, name, map_, ext
        self.hub, self.buffer_obj, self.runout_lane = "direct", object(), None
        self.unit_obj = Unit()
        self.prep_state = self.load_state = self.raw_load_state = True
        self.dist_hub, self.load_es, self.short_move_dis = 900.0, "load", 10.0
        self.status, self.tool_loaded = AFCLaneState.LOADED, False
        self._synced_to_extruder = False      # AFC's flag
        self.kl_synced = False                # the stepper on the extruder's trapq (Klipper level)
        lane_self = self

        class _Stepper:
            def get_trapq(s):
                return "extruder_trapq" if lane_self.kl_synced else None

        class _ES:
            stepper = _Stepper()
        self.extruder_stepper = _ES()
        self.enabled = False
        self.rammed = False
        self.material, self.color = "PLA", "#FF0000"
        self.fila_prep = Sensor(printer, name + "_prep")
        self.loaded_to_hub = False
        self.net = 0.0
        self.fullname = "AFC_stepper " + name
        # a physical model for INDX_BRIDGE_CALIBRATE (None: the old, simple behaviour)
        self.path = None          # mm from the load sensor to the tool's gears
        self.tip = 0.0            # mm the filament tip is past the load sensor
        self.comp = 6.0           # mm more the lane pushes before the advance switch closes
        self.adv_at_rest = False  # a buffer wired wrong: advance closed before anything moves
        self.blind_past_gears = 0.0  # mm the ram's blind part pushed past the gears
        self.homing_fails = False    # AFC's homing move raises (an MCU or endstop problem)
        self.speeds = []             # speed modes of move_to calls

    def prep_switch(self, state):
        """The prep switch changes: AFC's handle_prep_runout."""
        self.prep_state = state
        self.fila_prep.runout_helper.note_filament_present(self.printer.reactor.monotonic(), state)
        if (not state and self.afc.function.get_current_lane_obj() is self and self.afc.function.is_printing()
                and self.raw_load_state):
            # AFC v1.3.0 (AFC_lane.py): from the sensor's callback, the lock
            # not held: gcmd="callback", by keyword
            kw = {"gcmd": "callback"} if NEW_AFC else {}
            if self.runout_lane is not None:
                self._perform_infinite_runout(**kw)
            else:
                self._perform_pause_runout(**kw)

    if NEW_AFC:
        def _perform_pause_runout(self, gcmd):
            afc_ctx(self.printer.gcode, "_perform_pause_runout", gcmd)
            LOG.append("afc pause_runout %s" % self.name)

        def _perform_infinite_runout(self, gcmd):
            afc_ctx(self.printer.gcode, "_perform_infinite_runout", gcmd)
            LOG.append("afc infinite_runout %s" % self.name)

        def sync_to_extruder(self, update_current=True, *, gcmd):
            afc_ctx(self.printer.gcode, "sync_to_extruder", gcmd)
            self._sync()

        def unsync_to_extruder(self, update_current=True, *, gcmd):
            afc_ctx(self.printer.gcode, "unsync_to_extruder", gcmd)
            self._unsync()

        def move_to(self, distance, speed_mode, endstop=None, assist_active=None, use_homing=True, *, gcmd):
            afc_ctx(self.printer.gcode, "move_to", gcmd)
            return self._move_to(distance, speed_mode, endstop, assist_active, use_homing)

        def move_advanced(self, distance, speed_mode, assist_active=None, *, gcmd):
            afc_ctx(self.printer.gcode, "move_advanced", gcmd)
            return self._move_advanced(distance, speed_mode, assist_active)
    else:
        def _perform_pause_runout(self):
            LOG.append("afc pause_runout %s" % self.name)

        def _perform_infinite_runout(self):
            LOG.append("afc infinite_runout %s" % self.name)

        def sync_to_extruder(self, update_current=True):
            self._sync()

        def unsync_to_extruder(self, update_current=True):
            self._unsync()

        def move_to(self, distance, speed_mode, endstop=None, assist_active=None, use_homing=True):
            return self._move_to(distance, speed_mode, endstop, assist_active, use_homing)

        def move_advanced(self, distance, speed_mode, assist_active=None):
            return self._move_advanced(distance, speed_mode, assist_active)

    def _sync(self):
        # as AFC: skipped when its own record says synced already
        if not self._synced_to_extruder:
            self.kl_synced = True
        self._synced_to_extruder = True

    def _unsync(self):
        self._synced_to_extruder = self.kl_synced = False

    if NEW_AFC:
        def set_tool_loaded(self, normal_toolchange=False, *, gcmd):
            afc_ctx(self.printer.gcode, "set_tool_loaded", gcmd)
            self._set_tool_loaded()

        def set_tool_unloaded(self, normal_toolchange=False, *, gcmd):
            afc_ctx(self.printer.gcode, "set_tool_unloaded", gcmd)
            self._set_tool_unloaded()
    else:
        def set_tool_loaded(self, normal_toolchange=False):
            self._set_tool_loaded()

        def set_tool_unloaded(self, normal_toolchange=False):
            self._set_tool_unloaded()

    def _set_tool_loaded(self):
        self.tool_loaded, self.status = True, AFCLaneState.TOOLED
        self.extruder_obj.lane_loaded = self.name

    def _set_tool_unloaded(self):
        self.tool_loaded, self.status = False, AFCLaneState.NONE
        self.extruder_obj.lane_loaded = None

    def do_enable(self, on):
        self.enabled = on

    def get_toolhead_endstop(self):
        return "buffer"

    def get_toolhead_pre_sensor_state(self):
        if self.path is not None:
            return self.adv_at_rest or self.tip >= self.path + self.comp
        return self.rammed

    def _move_to(self, distance, speed_mode, endstop=None, assist_active=None, use_homing=True):
        LOG.append("lane_move %s %.0f %s kl_synced=%s" % (self.name, distance, endstop, self.kl_synced))
        self.speeds.append(speed_mode)
        if self.path is not None and use_homing and self.homing_fails:
            return (False, 0.0, AFCMoveWarning.ERROR)
        if self.path is not None and use_homing:
            total = abs(distance) + 50.0                         # AFC's homing_overshoot
            if distance > 0 and endstop == "buffer":
                trig = self.path + self.comp - self.tip
                if trig <= total:
                    moved = trig + (3.0 if speed_mode != SpeedMode.SHORT else 0.2)   # stops just past the trigger
                    self.tip += moved
                    return (True, moved, AFCMoveWarning.NONE)
                self.tip += total
                return (False, total, AFCMoveWarning.NONE)        # AFC: no trigger is not an error
            if distance < 0 and endstop == "load":
                if self.tip <= total:
                    moved, self.tip = self.tip, 0.0
                    return (True, moved, AFCMoveWarning.NONE)
                # what AFC v1.3.0's own code gives (test_real_afc.py): no error,
                # a warning about the distance, and the target as "moved"
                self.tip -= total
                return (False, -total, AFCMoveWarning.WARN)
        return (True, abs(distance), AFCMoveWarning.NONE)

    def _move_advanced(self, distance, speed_mode, assist_active=None):
        self.net += distance
        if self.path is not None:
            self.tip += distance
        LOG.append("lane_adv %s %.3f kl_synced=%s" % (self.name, distance, self.kl_synced))


class Function:
    def __init__(self, afc):
        self.afc = afc

    def get_current_lane_obj(self):
        n = self.afc.ext.lane_loaded
        return self.afc.lanes.get(n) if n else None

    def ConfigRewrite(self, section, key, value, msg=""):
        LOG.append("config_rewrite [%s] %s: %s" % (section, key, value))

    if NEW_AFC:
        def handle_activate_extruder(self, eventtime, gcmd):
            afc_ctx(self.afc.printer.gcode, "handle_activate_extruder", gcmd)
            self._activate({"gcmd": gcmd})
    else:
        def handle_activate_extruder(self, gcmd=None):      # AFC DEV 1e400e2's
            if gcmd is not None and not isinstance(gcmd, Gcmd):
                raise TypeError("old AFC: gcmd=%r is not a GCodeCommand" % (gcmd,))
            self._activate({})

    def _activate(self, kw):
        cur = self.get_current_lane_obj()
        for l in self.afc.lanes.values():
            if l is not cur:
                l.do_enable(False)
                l.unsync_to_extruder(**kw)
        if cur is not None:
            cur.do_enable(True)
            cur.sync_to_extruder(**kw)

    def is_printing(self, check_movement=False):
        return self.afc.printer.objects["print_stats"].state == "printing"


class Err:
    AFC_RENAME_PAUSE_NAME = "_AFC_RENAMED_PAUSE_"
    AFC_RENAME_RESUME_NAME = "_AFC_RENAMED_RESUME_"

    def __init__(self):
        self.reset = 0

    if NEW_AFC:
        def AFC_error(self, msg, pause=True, stack_name=None, *, gcmd):
            afc_ctx(self.gcode, "AFC_error", gcmd)
            LOG.append("afc_error " + msg)
    else:
        def AFC_error(self, msg, pause=True):
            LOG.append("afc_error " + msg)

    def cmd_AFC_PAUSE(self, gcmd):
        LOG.append("AFC PAUSE moves (z hop)")

    def cmd_AFC_RESUME(self, gcmd):
        LOG.append("AFC RESUME moves (restore_pos)")

    def reset_failure(self):
        self.reset += 1


class AFC:
    homing_enabled = True
    home_to_tool = True
    in_toolchange = False

    def __init__(self, printer):
        self.printer = printer
        self.ext = Ext()
        self.function = Function(self)
        self.error = Err()
        self.error.gcode = printer.gcode
        self.lanes = {}
        for i in range(4):
            n = "lane%d" % (i + 1)
            self.lanes[n] = Lane(self, printer, n, "T%d" % i, self.ext)
        printer.register_event_handler("klippy:connect", self._connect)

    def _connect(self):
        g = self.printer.gcode
        g.register_command("CHANGE_TOOL", self.cmd_CHANGE_TOOL)
        for lane in self.lanes.values():          # TcmdAssign: T<n> for a lane with map:
            g.register_command(lane.map, lambda gcmd, l=lane: self.CHANGE_TOOL(l, **self._kw(gcmd)))

    @staticmethod
    def _kw(gcmd):
        return {"gcmd": gcmd} if NEW_AFC else {}

    def ready(self):
        # AFC's klippy:ready, here after the bridge's: AFC takes M104/M109
        g = self.printer.gcode
        for c in ("M104", "M109"):
            g.register_command(c, None)
            g.register_command(c, lambda gcmd, c=c: LOG.append("AFC %s heats the shared extruder" % c))

    def prep(self):
        """AFC's PREP, 2 s after ready: PAUSE and RESUME renamed to AFC's
        (by the error object's attributes at that moment)."""
        g = self.printer.gcode
        for name, new, attr in (("PAUSE", self.error.AFC_RENAME_PAUSE_NAME, "cmd_AFC_PAUSE"),
                                ("RESUME", self.error.AFC_RENAME_RESUME_NAME, "cmd_AFC_RESUME")):
            prev = g.register_command(name, None)
            g.register_command(new, prev)
            g.register_command(name, getattr(self.error, attr))

    def cmd_CHANGE_TOOL(self, gcmd):
        lane = gcmd.get("LANE", None)
        if lane is None:
            raise GError("AFC CHANGE_TOOL: LANE= needed")
        self.CHANGE_TOOL(self.lanes[lane], **self._kw(gcmd))

    def save_vars(self):
        pass

    if NEW_AFC:
        def CHANGE_TOOL(self, cur_lane, purge_length=None, restore_pos=True, new_extruder_temp=None, *, gcmd):
            LOG.append("AFC CHANGE_TOOL ran")

        def TOOL_LOAD(self, cur_lane, purge_length=None, set_start_time=False, load_to_gears=False,
                      restore_temp=True, *, gcmd):
            LOG.append("AFC TOOL_LOAD ran")

        def TOOL_UNLOAD(self, cur_lane, set_start_time=True, force_unload=False, restore_temp=True, *, gcmd):
            LOG.append("AFC TOOL_UNLOAD ran")

        def LANE_UNLOAD(self, cur_lane, gcmd):
            afc_ctx(self.printer.gcode, "LANE_UNLOAD", gcmd)
            LOG.append("AFC LANE_UNLOAD %s gcmd" % cur_lane.name)
    else:
        def CHANGE_TOOL(self, cur_lane, purge_length=None, restore_pos=True, new_extruder_temp=None):
            LOG.append("AFC CHANGE_TOOL ran")

        def TOOL_LOAD(self, cur_lane, purge_length=None, set_start_time=False):
            LOG.append("AFC TOOL_LOAD ran")

        def TOOL_UNLOAD(self, cur_lane, set_start_time=True, force_unload=False):
            LOG.append("AFC TOOL_UNLOAD ran")

        def LANE_UNLOAD(self, cur_lane, gcmd=None):     # AFC DEV's signature
            LOG.append("AFC LANE_UNLOAD %s%s" % (cur_lane.name, " gcmd" if gcmd is not None else ""))


# ---- INDX fakes -----------------------------------------------------------

class Manager:
    name = "indx_bridge"
    owns_tool_commands = False


class Api:
    def __init__(self, printer):
        self.p = printer
        self.manager = Manager()
        self.extra = {}             # more indx_api status fields for a test (nozzle_max_temp, no_heat_tools)

    def get_status(self, t):
        sv = self.p.objects["save_variables"].allVariables
        act = sv.get("active_tool", -1)
        # beta.6: a tool kept on the head without proof (seat_suspect) is "attention"
        tools = [{"state": "attention" if sv.get("seat_suspect", -1) == n else ("on_head" if n == act else "docked")}
                 for n in range(4)]
        st = {"active_tool": act, "tool_count": 4, "tools": tools}
        st.update(self.extra)
        return st


class Remap:
    """indx_remap as beta.5 has it, as far as the bridge touches it:
    including its run_script calls inside commands."""
    def __init__(self, printer):
        self.printer, self.gcode, self.reactor = printer, printer.gcode, printer.reactor
        self.state, self.join_on, self.map, self.ran_out = "", True, {}, []
        self.sensors, self.dock_of, self.sensor_names = {}, {}, []
        self.join, self.join_next, self.join_busy, self.joins = {}, {}, None, []
        self.partner = {}
        self.change_busy = False
        self.last_busy = False
        printer.register_event_handler("klippy:ready", self._ready)
        printer.register_event_handler("filament:runout", self._ev_runout)
        printer.register_event_handler("filament:insert", self._ev_insert)
        self.gcode.register_command("INDX_RUNOUT", self.cmd_RUNOUT)
        self.gcode.register_command("_INDX_REMAP_JOINED", self.cmd_JOINED)
        self.gcode.register_command("INDX_REMAP_PLAN", self.cmd_PLAN)

    def _ready(self):
        self.reactor.register_timer(self._watch)

    def _manager(self):
        return self.printer.objects["indx_api"].manager

    def _print_state(self):
        return self.printer.objects["print_stats"].state

    def _active_tool(self):
        return self.printer.objects["save_variables"].allVariables.get("active_tool", -1)

    def cmd_PLAN(self, gcmd):
        self.map, self.ran_out = {}, []
        self.state = "off" if self._manager() is not None else "ok"

    def slicer_to_dock(self, k):
        return self.map.get(k, k) if self.state == "ok" and self._print_state() in ("printing", "paused") else k

    def _ev_runout(self, eventtime, name):
        d = self.dock_of.get(name)
        if d is not None:
            self.reactor.register_callback(lambda e: self._runout(d))

    def _ev_insert(self, eventtime, name):
        d = self.dock_of.get(name)
        if d is not None and d in self.ran_out:
            self.ran_out.remove(d)

    def cmd_RUNOUT(self, gcmd):
        d = gcmd.get_int("DOCK")
        if gcmd.get_int("PRESENT", 0):
            if d in self.ran_out:
                self.ran_out.remove(d)
            return
        self._runout(d, gcmd)

    def _runout(self, d, gcmd=None):
        st = self._print_state()
        if st not in ("printing", "paused"):
            return
        if d not in self.ran_out:
            self.ran_out.append(d)
        to = self.partner.get(d) if (self.join_on and self.state == "ok") else None
        if to is None:
            if st == "printing":
                self.gcode.run_script("PAUSE")
            return
        act = self._active_tool()
        if act == d and st == "printing" and not self.change_busy:
            self._start_join(d, to)
        elif act == d and st == "printing":
            self.join_busy = (d, to)
        else:
            self.map[d] = to

    def _start_join(self, d, to):
        if d in self.ran_out and self._active_tool() == d and self._print_state() == "printing":
            self.map[d] = to
            rec = {"from": d, "to": to}
            if self.join:
                self.join_next = rec
                return
            self.join = rec
            self.gcode.run_script("_INDX_SPOOL_JOIN")

    def cmd_JOINED(self, gcmd):
        nxt = self.join_next
        self.join, self.join_next = {}, {}
        if nxt:
            self.join = nxt
            self.gcode.run_script("_INDX_SPOOL_JOIN")

    def _watch(self, eventtime):
        busy = self.change_busy
        if self.last_busy and not busy and self.join_busy is not None:
            frm, to = self.join_busy
            self.join_busy = None
            self.map[frm] = to
        self.last_busy = busy
        return eventtime + 0.5


class Indx:
    """INDX's macros as commands."""
    def __init__(self, printer):
        self.p = printer
        g = printer.gcode
        for name in ("_INDX_CHANGE_TOOL", "INDX_CHANGE_TOOL", "LOAD_FILAMENT", "INDX_UNLOAD", "_INDX_UNLOAD_PULL", "_TC_LATCH_MOVE",
                     "INDX_SET_TEMP", "PAUSE", "RESUME", "_INDX_SPOOL_JOIN", "INDX_PRINT_START", "INDX_SET_MATERIAL", "INDX_PRIME_TEST"):
            g.register_command(name, getattr(self, "c_" + name.lstrip("_").lower()))
        g.register_command("INDX_LOAD_FILAMENT", self.c_indx_load_filament_feed)   # INDX's heater module
        self.drop_sync_before_feed = False
        printer.objects["gcode_macro LOAD_FILAMENT"] = Macro(filament_presets={"PLA": {}, "PETG": {}, "ABS": {}, "ASA": {}, "PA": {}, "PC": {}, "TPU": {}})
        printer.objects["gcode_macro INDX_UNLOAD"] = Macro(unload_length=65, unload_speed=15)
        printer.objects["gcode_macro _INDX_CONSTANTS"] = Macro(run_current=0.6)
        printer.objects["gcode_macro INDX_PRIME_TEST"] = Macro()
        printer.objects["gcode_macro TOOL_POSITIONS"] = Macro(tool_count=4, no_heat_tools=[])
        printer.objects["gcode_macro _TOOLCHANGE_VARS"] = Macro(change_busy=0)
        printer.objects["gcode_macro _INDX_BRIDGE"] = Macro(spool_join=True, print_check="warn", load_type="none", prime_test=False,
                                                         ram_relief=0.0, unload_chunk=8.0)

    @property
    def sv(self):
        return self.p.objects["save_variables"].allVariables

    def lanes(self):
        return list(self.p.objects["AFC"].lanes.values())

    def following(self):
        return ",".join(l.name for l in self.lanes() if l.kl_synced) or "none"

    def ev(self, e, **kw):
        self.p.send_event("indx:" + e, {k.upper(): str(v) for k, v in kw.items()})

    def latch(self, what):
        """A latch move with a tool manager: every synced stepper off the
        extruder (Klipper level; AFC's flag stays), the move, back on."""
        on = [l for l in self.lanes() if l.kl_synced]
        for l in on:
            l.kl_synced = False
        LOG.append("%s following=%s" % (what, self.following()))
        for l in on:
            l.kl_synced = True

    def change(self, t):
        act = self.sv.get("active_tool", -1)
        if act == t:
            return
        if act >= 0:
            self.latch("latch move")
            self.sv["active_tool"] = -1
            self.ev("after_park", tool=act)
        self.latch("latch move")
        self.sv["active_tool"] = t
        self.ev("after_pickup", tool=t)

    def c_indx_change_tool(self, g):
        self.change(g.get_int("TOOL"))

    def set_active(self, t):
        # _INDX_SET_ACTIVE_TOOL: every write of active_tool fires tool_state
        self.sv["active_tool"] = t
        self.ev("tool_state", tool=t)

    def by_hand(self, what, t=-1):
        if what == "seat":            # INDX_SEAT_TOOL_BY_HAND TOOL=t
            self.latch("latch move")
            self.sv["seat_suspect"] = -1
            self.set_active(t)
        elif what == "release":       # INDX_RELEASE_TOOL_BY_HAND
            self.latch("latch move")
            self.sv["seat_suspect"] = -1
            self.set_active(-1)
        elif what == "forget":        # INDX_FORGET_TOOL
            self.sv["seat_suspect"] = -1
            self.set_active(-1)
        elif what == "stopped_park":  # beta.6: "T<n> may still be on the head", the stop
            act = self.sv.get("active_tool", -1)
            self.latch("latch move")
            self.sv["seat_suspect"] = act
            self.set_active(act)
            self.ev("stop", reason="T%d may still be on the head" % act, tool=act)

    def c_indx_set_temp(self, g):
        pass

    def c_indx_load_filament_feed(self, g):
        t = self.sv.get("active_tool", -1)
        LOG.append("feed T%d following=%s" % (t, self.following()))

    def c_indx_set_material(self, g):
        self.sv["t%d_color" % g.get_int("TOOL")] = g.get("COLOR")

    def c_indx_prime_test(self, g):
        pass

    def c_load_filament(self, g):
        t = g.get_int("TOOL")
        self.change(t)
        if self.drop_sync_before_feed:
            # something unsyncs the lane in Klipper behind AFC's back (AFC's flag stays)
            for l in self.lanes():
                l.kl_synced = False
        self.p.gcode.run_script_from_command("INDX_LOAD_FILAMENT APPLY=0 SAVE=0")
        self.sv["t%d_material" % t] = g.get("TYPE")
        self.ev("filament_state", tool=t, loaded=1)

    def c_indx_unload(self, g):
        t = g.get_int("TOOL")
        self.change(t)
        LOG.append("tip T%d following=%s" % (t, self.following()))
        self.p.gcode.run_script_from_command("_INDX_UNLOAD_PULL TOOL=%d" % t)
        self.sv["t%d_material" % t] = "NONE"
        self.ev("filament_state", tool=t, loaded=0)

    def c_indx_unload_pull(self, g):
        # stock: one 65 mm latch move
        self.p.gcode.run_script_from_command("_TC_LATCH_MOVE E=-65 F=900 I=0.6")

    def c_tc_latch_move(self, g):
        self.latch("latch E=%.3f" % g.get_float("E"))

    def c_pause(self, g):
        LOG.append("INDX PAUSE")
        self.p.objects["pause_resume"].is_paused = True
        self.p.objects["print_stats"].state = "paused"
        self.p.objects["gcode_move"].pos = [300.0, 300.0, 15.0, 0.0]     # the pause park

    def c_resume(self, g):
        LOG.append("INDX RESUME")
        self.p.objects["pause_resume"].is_paused = False
        self.p.objects["print_stats"].state = "printing"

    def c_indx_spool_join(self, g):
        r = self.p.objects["indx_remap"]
        LOG.append("spool join T%s -> T%s" % (r.join.get("from"), r.join.get("to")))
        self.change(r.join["to"])
        self.p.gcode.run_script_from_command("_INDX_REMAP_JOINED")

    def c_indx_print_start(self, g):
        self.p.objects["print_stats"].state = "printing"
        self.p.gcode.run_script_from_command("INDX_REMAP_PLAN " + g.get_raw_command_parameters())
        self.ev("before_prime", docks=g.get("TOOLS", ""), first=0)


FAILS = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "  -> %s" % (info,)))
    if not ok:
        FAILS.append(name)


def setup(manager=True, opts=None, pre=None, remap_cls=Remap):
    del LOG[:]
    p = Printer()
    afc = AFC(p)
    api = Api(p)
    if not manager:
        api.manager = None
    p.objects.update({"AFC": afc, "indx_api": api})
    indx = Indx(p)
    p.indx = indx
    remap = remap_cls(p)
    p.objects["indx_remap"] = remap
    def save_variable(g, sv=p.objects["save_variables"].allVariables):
        import ast
        sv[g.get("VARIABLE")] = ast.literal_eval(g.get("VALUE"))
    if "SAVE_VARIABLE" not in p.gcode.ready_gcode_handlers:
        p.gcode.register_command("SAVE_VARIABLE", save_variable)
    if pre:
        pre(p, afc)
    o = {"lanes": "lane1, lane2, lane3, lane4"}
    o.update(opts or {})
    b = indx_bridge.IndxBridge(Config(p, o))
    p.objects["indx_bridge"] = b
    p.send_event("klippy:connect")
    p.send_event("klippy:ready")
    afc.ready()                 # AFC's ready after the bridge's: the worst order
    p.reactor.run()             # the bridge's late checks
    afc.prep()
    p.reactor.run()
    del LOG[:]
    return p, afc, api, remap, b


def synced(afc):
    return [l.name for l in afc.lanes.values() if l._synced_to_extruder]


def err(fn):
    try:
        fn()
        return None
    except GError as e:
        return str(e)


def no_deadlock():
    return not any(l.startswith("DEADLOCK") for l in LOG)
