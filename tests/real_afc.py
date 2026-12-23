# AFC's own code on a pretend printer, for test_real_afc.py.
#
# Loaded from an AFC checkout and run unchanged: AFC.py, AFC_BoxTurtle,
# AFC_stepper, AFC_lane, AFC_unit, AFC_buffer, AFC_hub, AFC_extruder,
# AFC_functions, AFC_error, AFC_spool, AFC_prep and what they import, set up
# from a config like the guide's (hub: direct, a buffer per lane,
# pin_tool_start: buffer). So the bridge's calls meet AFC's real signatures,
# return values and side effects.
#
# Pretend: Klipper's modules (motors, endstops, buttons, homing, pins), the
# filament itself, Moonraker/Spoolman, and INDX (fakes.py).
#
# The filament of one lane:
#   feed   mm the lane's motor has pushed past the load sensor
#   tip    mm the filament's end is past the load sensor
#   path   mm from the load sensor to the tool's gears. The gears hold still,
#          so a tip that gets there stops until INDX's extruder takes it
#   feed - tip is what sits compressed in the buffer; its advance switch is
#   closed from `comp` mm on.

import configparser
import contextlib
import importlib
import json
import math
import os
import re
import sys
import tempfile
import types

import fakes
from fakes import LOG, GError, Gcmd, Gcode, Indx, Printer, Reactor, Remap, RunoutHelper, Toolhead

LANES = 4
CONFIG = """
[AFC]
VarFile: %(var)s
moonraker_timeout: 0
long_moves_speed: 150
short_moves_speed: 50
[AFC_prep]
enable: False
[AFC_hub Turtle_1]
switch_pin: virtual
[AFC_extruder extruder]
pin_tool_start: buffer
[AFC_BoxTurtle Turtle_1]
hub: Turtle_1
extruder: extruder
""" + "".join("""
[AFC_buffer TN_%d]
advance_pin: ^Turtle_1:ADV%d
trailing_pin: ^Turtle_1:TRL%d
[AFC_stepper lane%d]
unit: Turtle_1:%d
step_pin: Turtle_1:M%d_STEP
hub: direct
map: T%d
buffer: TN_%d
dist_hub: 900
prep: ^!Turtle_1:TRG%d
load: ^Turtle_1:EXT%d
""" % (n, n, n, n, n, n, n - 1, n, n, n) for n in range(1, LANES + 1))


# ---- the filament ----------------------------------------------------------

class Filament:
    def __init__(self, world, n):
        self.world, self.n = world, n
        self.path, self.comp = 935.0, 6.0
        self.feed = self.tip = 5.0
        self.spool = True             # filament at the prep sensor
        self.held = False             # in the gears, moved by the extruder
        self.slip_back = 0.0          # share of a move back that slips at the lane's motor
        self.snag = None              # mm: something in the tube stops the tip here
        self.pins = {}
        self.most = 0.0               # the most the buffer was ever compressed
        self.stepper = None

    def _stop(self):
        return self.path if self.snag is None else min(self.path, self.snag)

    def settle(self):
        if not self.held:
            self.tip = min(self.feed, self._stop())
        self.most = max(self.most, self.feed - self.tip)
        self.world.pins_changed(self)

    def lane_moves(self, d):
        self.feed += d if d > 0 else d * (1.0 - self.slip_back)
        self.settle()

    def extruder_moves(self, d, following):
        """INDX's extruder moves D mm with this lane's tool on the head."""
        if self.held:
            self.tip += d
        if following:
            self.feed += d
        if self.held and self.tip <= self.path:
            self.held = False         # out of the gears
        self.settle()

    def state(self, what):
        return {"ADV": self.feed - self.tip >= self.comp, "TRL": self.feed - self.tip <= -self.comp,
                "EXT": self.tip > 0.0 and self.spool, "TRG": self.spool}[what]


class World:
    """The filaments, the switches and Klipper's button reports."""
    def __init__(self, reactor):
        self.reactor = reactor
        self.filaments = {}
        self.callbacks = {}           # pin -> [button callback]
        self.lag = 0.0                # s a switch's report comes after the switch (homing does not wait for it)
        self.failing = None           # homing raises this (an MCU problem)

    def filament(self, n):
        return self.filaments.setdefault(n, Filament(self, n))

    def of_pin(self, pin):
        m = re.match(r"^[\^!~]*Turtle_1:([A-Z]+)(\d+)$", pin)
        return (self.filament(int(m.group(2))), m.group(1)) if m else (None, None)

    def register(self, pin, cb):
        f, what = self.of_pin(pin)
        if f is None or what not in ("ADV", "TRL", "EXT", "TRG"):
            return
        self.callbacks.setdefault((f.n, what), []).append(cb)
        f.pins.setdefault(what, False)

    def pins_changed(self, f):
        for what, was in list(f.pins.items()):
            now = f.state(what)
            if now == was:
                continue
            f.pins[what] = now
            self.reactor.at(self.lag, lambda e, n=f.n, w=what, s=now: self.report(n, w, s, e))

    def report(self, n, what, state, eventtime):
        for cb in self.callbacks.get((n, what), []):
            cb(eventtime, state)


class RealReactor(Reactor):
    NOW = 0.0

    def __init__(self):
        Reactor.__init__(self)
        self.due = []

    def at(self, delay, cb):
        if delay <= 0:
            cb(self.now)
        else:
            self.due.append((self.now + delay, cb))

    def pause(self, until):
        self.now = max(self.now, until)
        for t, cb in sorted([d for d in self.due if d[0] <= self.now], key=lambda d: d[0]):
            self.due.remove((t, cb))
            cb(self.now)
        return self.now

    def mutex(self, is_locked=False):
        return contextlib.nullcontext()

    # AFC's own timers (its weight count, spooler assist): never run here
    def register_timer(self, cb, waketime=None):
        if type(getattr(cb, "__self__", None)).__module__.startswith("extras."):
            return cb
        return Reactor.register_timer(self, cb, waketime)

    def update_timer(self, timer, waketime):
        pass

    def unregister_timer(self, timer):
        pass

    def register_async_callback(self, cb, waketime=None):
        self.register_callback(cb)


# ---- Klipper's modules -----------------------------------------------------

class Stepper:
    def __init__(self, fil):
        self.fil, self.trapq, self.rd, self.moved = fil, None, 4.65, 0.0
        fil.stepper = self

    def set_trapq(self, tq):
        old, self.trapq = self.trapq, tq
        if isinstance(tq, Trapq):
            tq.stepper = self
        return old

    def get_trapq(self):
        return self.trapq

    def set_stepper_kinematics(self, sk):
        return None

    def set_position(self, pos):
        pass

    def get_commanded_position(self):
        return 0.0

    def generate_steps(self, t):
        pass

    def get_mcu_position(self):
        return int(round(self.moved * 100))

    def get_step_dist(self):
        return 0.01

    def get_rotation_distance(self):
        return self.rd, 200

    def set_rotation_distance(self, rd):
        self.rd = rd

    def get_name(self):
        return "lane%d" % self.fil.n

    def run(self, d):
        self.moved += d
        self.fil.lane_moves(d)


class Trapq:
    stepper = None


class ExtruderStepper:
    """kinematics/extruder.py's, as far as AFC and INDX use it."""
    def __init__(self, config):
        self.printer = config.get_printer()
        n = int(re.search(r"(\d+)$", config.get_name()).group(1))
        self.stepper = Stepper(self.printer.world.filament(n))
        self.motion_queue = None

    def sync_to_extruder(self, name):
        self.motion_queue = name or None
        self.stepper.set_trapq("extruder_trapq" if name else None)


class FfiLib:
    """chelper's C library: a move put on a lane's own trapq is made at once."""
    def cartesian_stepper_alloc(self, *a):
        return object()

    def trapq_alloc(self):
        return Trapq()

    def trapq_append(self, trapq, print_time, accel_t, cruise_t, decel_t, x, y, z, rx, ry, rz, start_v, cruise_v, accel):
        trapq.stepper.run(rx * cruise_v * (accel_t / 2.0 + cruise_t + decel_t / 2.0))

    def trapq_finalize_moves(self, *a):
        pass

    def trapq_free(self, *a):
        pass

    def free(self, *a):
        pass

    def itersolve_get_commanded_pos(self, sk):
        return 0.0


class FfiMain:
    ARGS = {"trapq_append": 14, "cartesian_stepper_alloc": 1}

    def gc(self, o, free):
        return o

    def typeof(self, fn):
        return types.SimpleNamespace(args=[None] * self.ARGS[fn.__name__])


FFI = (FfiMain(), FfiLib())


def calc_move_time(dist, speed, accel):
    # klippy/extras/force_move.py's
    axis_r, dist = (1.0, dist) if dist >= 0 else (-1.0, -dist)
    if not accel or not dist:
        return axis_r, 0.0, dist / speed, speed
    v2 = dist * accel
    if v2 < speed ** 2:
        speed = math.sqrt(v2)
    accel_t = speed / accel
    return axis_r, accel_t, (dist - accel_t * speed) / speed, speed


class Homing:
    """Kalico's PrinterHoming.manual_home: until the endstop is as asked,
    else the whole way and an error."""
    def __init__(self, printer):
        self.printer = printer

    def manual_home(self, toolhead, endstops, pos, speed, triggered, check_triggered, gcmd):
        world = self.printer.world
        if world.failing:
            raise self.printer.command_error(world.failing)
        es, name = endstops[0]
        fil, what = world.of_pin(es.pin)
        stepper = toolhead.get_steppers()[0]
        assert stepper in es.steppers, "the endstop %s is not this lane's" % name
        left, step = abs(pos[0]), math.copysign(0.25, pos[0])
        while fil.state(what) != bool(triggered) and left > 0:
            stepper.run(step)
            left -= 0.25
        hit = fil.state(what) == bool(triggered)
        toolhead.set_position([0.0, 0.0, 0.0, 0.0])
        if check_triggered and not hit:
            raise self.printer.command_error("No trigger on %s after full movement" % name)


class Endstop:
    def __init__(self, pin):
        self.pin, self.steppers = pin, []

    def add_stepper(self, s):
        self.steppers.append(s)


class Pins:
    def register_chip(self, name, chip):
        pass

    def allow_multi_use_pin(self, pin):
        pass

    def parse_pin(self, pin, can_invert=False, can_pullup=False):
        return {"pin": pin}

    def setup_pin(self, kind, pin):
        return Endstop(pin)


class Buttons:
    def __init__(self, world):
        self.world = world

    def register_buttons(self, pins, cb):
        for p in pins:
            self.world.register(p, cb)


class SwitchSensor:
    def __init__(self, config):
        printer = config.get_printer()
        self.runout_helper = RunoutHelper(printer, config.get_name().split()[-1])
        self.runout_helper.filament_present = False
        printer.load_object(config, "buttons").register_buttons(
            [config.get("switch_pin")], lambda e, s: self.runout_helper.note_filament_present(e, bool(s)))


class EnableLine:
    def __init__(self):
        self.on = False

    def is_motor_enabled(self):
        return self.on


class StepperEnable:
    def __init__(self):
        self.enable_lines = {"AFC_stepper lane%d" % (i + 1): EnableLine() for i in range(LANES)}

    def set_motors_enable(self, names, on):
        for n in names:
            self.enable_lines[n].on = bool(on)


class RealToolhead(Toolhead):
    kin_flush_delay = 0.0

    def get_kinematics(self):
        return types.SimpleNamespace(get_status=lambda t: {"homed_axes": self.homed})

    def get_last_move_time(self):
        return 0.0

    def dwell(self, t):
        pass

    def flush_step_generation(self):
        pass

    def note_mcu_movequeue_activity(self, t):
        pass


class Webhooks:
    _remote_methods = {"spoolman_set_active_spool": True}

    def register_endpoint(self, path, cb):
        pass

    def call_remote_method(self, name, **kw):
        LOG.append("remote %s %s" % (name, kw))


class Moonraker:
    """AFC's AFC_moonraker, with the spools a test gives it."""
    spools = {}
    server = "http://spoolman"        # None: no [spoolman] in Moonraker
    spoolman_version = (0, 27, 0)

    def __init__(self, *a, **kw):
        pass

    def wait_for_moonraker(self, *a, **kw):
        return True

    def get_spoolman_server(self):
        return self.server

    def check_for_td1(self):
        return False, False, False

    def get_afc_stats(self):
        return None

    def get_spool(self, sid, cb):
        cb(self.spools.get(sid))

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a, **kw: None


class RealGcmd(Gcmd):
    done = False

    def get_commandline(self):
        return self.line

    def respond_raw(self, msg):
        self.gcode.respond_info(msg)

    respond = respond_raw

    def run_script(self, script):
        # Kalico: a command's own context, gone once the command is over
        if self.done:
            raise GError("this command's context is no longer valid: %s" % self.line)
        self.gcode._lines(script)


class RealGcode(Gcode):
    def __init__(self, printer):
        Gcode.__init__(self, printer)
        self.mux = {}
        self.output_callbacks = [sys.modules["webhooks"].GCodeHelper().say]

    def _lines(self, script):
        for line in [l.strip() for l in script.split("\n") if l.strip()]:
            LOG.append("run " + line)
            g = RealGcmd(self, line)
            h = self.ready_gcode_handlers.get(g.name)
            try:
                if h is not None:
                    h(g)
            finally:
                g.done = True

    def run_script_from_command(self, script, gcmd=None):
        if gcmd is not None:
            return gcmd.run_script(script)
        return Gcode.run_script_from_command(self, script)

    def register_mux_command(self, cmd, key, value, fn, desc=None):
        if cmd not in self.mux:
            self.mux[cmd] = (key, {})
            self.register_command(cmd, lambda g, c=cmd: self._mux(c, g))
        self.mux[cmd][1][value] = fn

    def _mux(self, cmd, g):
        key, values = self.mux[cmd]
        v = g.get(key, None)
        if v not in values:
            raise GError("The value '%s' is not valid for %s" % (v, key))
        values[v](g)

    def create_gcode_command(self, cmd, line, params):
        g = RealGcmd(self, line or "NONE")
        g.params = dict(params)
        return g

    def respond_raw(self, msg):
        self.respond_info(msg)

    def get_command_help(self):
        return {}


class RealConfig:
    """configfile.ConfigWrapper, as far as AFC reads it."""
    error = configparser.Error

    def __init__(self, printer, fileconfig, access_tracking, section):
        self.printer, self.fileconfig, self.section = printer, fileconfig, section
        self.access_tracking = access_tracking

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.section

    def getsection(self, section):
        return RealConfig(self.printer, self.fileconfig, {}, section)

    def has_section(self, section):
        return self.fileconfig.has_section(section)

    def _get(self, option, default, conv):
        if self.fileconfig.has_option(self.section, option):
            return conv(self.fileconfig.get(self.section, option))
        if default is fakes.NODEF:
            raise self.error("Option '%s' in section '%s' must be specified" % (option, self.section))
        return default

    def get(self, option, default=fakes.NODEF, **kw):
        return self._get(option, default, str)

    def getint(self, option, default=fakes.NODEF, **kw):
        return self._get(option, default, int)

    def getfloat(self, option, default=fakes.NODEF, **kw):
        return self._get(option, default, float)

    def getboolean(self, option, default=fakes.NODEF, **kw):
        return self._get(option, default, lambda v: v.strip().lower() in ("1", "true", "yes", "on"))

    def getlist(self, option, default=fakes.NODEF, sep=",", **kw):
        return self._get(option, default, lambda v: tuple(x.strip() for x in v.split(sep) if x.strip()))

    getlists = getlist

    def deprecate(self, option, value=None):
        pass


class RealPrinter(Printer):
    config_error = configparser.Error
    command_error = GError

    def __init__(self, fileconfig):
        Printer.__init__(self)
        self.reactor = RealReactor()
        self.gcode = RealGcode(self)
        self.world = World(self.reactor)
        self.start_args = {}
        self.fileconfig = fileconfig
        self.objects.update({
            "gcode": self.gcode, "toolhead": RealToolhead(), "pins": Pins(), "buttons": Buttons(self.world),
            "homing": Homing(self), "webhooks": Webhooks(), "stepper_enable": StepperEnable(),
            "query_endstops": types.SimpleNamespace(register_endstop=lambda es, name: None),
            "idle_timeout": types.SimpleNamespace(idle_timeout=600, get_status=lambda t: {"state": "Ready"}),
            "mcu": types.SimpleNamespace(estimated_print_time=lambda t: t),
            "virtual_sdcard": types.SimpleNamespace(get_status=lambda t: {"is_active": False})})
        self.objects["extruder"] = self.objects["toolhead"].ext
        self.objects["extruder"].get_name = lambda: "extruder"
        self.objects["extruder"].name = "extruder"
        self.epos = 0.0               # what INDX's extruder motor has moved, latch moves too
        self.objects["extruder"].find_past_position = lambda print_time: self.epos
        self.objects["pause_resume"].send_pause_command = lambda: LOG.append("send_pause_command")
        self.objects["pause_resume"].send_resume_command = lambda: LOG.append("send_resume_command")

    def lookup_object(self, name, default=fakes.NODEF):
        if name in self.objects:
            return self.objects[name]
        if default is fakes.NODEF:
            raise self.config_error("Unknown config object '%s'" % name)
        return default

    def load_object(self, config, section, default=fakes.NODEF):
        if section in self.objects:
            return self.objects[section]
        parts = section.split()
        if parts[0] == "gcode_macro":
            obj = fakes.Macro()         # AFC lists its commands as macros for the web interfaces
        elif parts[0] == "filament_switch_sensor":
            obj = SwitchSensor(config.getsection(section))
        else:
            try:
                mod = importlib.import_module("extras." + parts[0])
            except ImportError:
                if default is not fakes.NODEF:
                    return default
                raise
            obj = getattr(mod, "load_config_prefix" if len(parts) > 1 else "load_config")(config.getsection(section))
        self.objects[section] = obj
        return obj

    def add_object(self, name, obj):
        self.objects[name] = obj

    def is_shutdown(self):
        return False

    def get_start_args(self):
        return self.start_args


def install_modules(extras_dir):
    """AFC's folder as the package `extras`, and Klipper's modules it imports."""
    def mod(name, **attrs):
        m = types.ModuleType(name)
        m.__dict__.update(attrs)
        sys.modules[name] = m
        return m
    extras = mod("extras")
    extras.__path__ = [extras_dir]
    mod("extras.force_move", calc_move_time=calc_move_time)
    mod("configfile", error=configparser.Error, ConfigWrapper=RealConfig)
    mod("gcode", CommandError=GError)
    mod("chelper", get_ffi=lambda: FFI)
    ext = mod("kinematics.extruder", ExtruderStepper=ExtruderStepper)
    mod("kinematics", extruder=ext)
    mod("klippy", Printer=RealPrinter, message_ready="Printer is ready")
    mod("queuelogger", QueueListener=type("QueueListener", (), {}), QueueHandler=type("QueueHandler", (), {}))
    mod("webhooks", GCodeHelper=type("GCodeHelper", (), {"say": lambda self, m: LOG.append("afc says " + str(m))}))
    afc = importlib.import_module("extras.AFC")
    afc.AFC_moonraker = Moonraker
    return afc


# ---- INDX on AFC's real lanes ----------------------------------------------

class RealIndx(Indx):
    FEED = 60.0          # mm INDX's load feeds until the melt zone, prime included

    def fil(self, d):
        return self.p.world.filament(d + 1)

    def on_extruder(self):
        # as indx_api's _extruder_steppers
        out = []
        for name, o in self.p.objects.items():
            es = getattr(o, "extruder_stepper", None)
            if name.startswith("AFC_stepper ") and es.stepper.get_trapq() == "extruder_trapq":
                out.append((name.split()[-1], es))
        return out

    def following(self):
        return ",".join(n for n, _ in self.on_extruder()) or "none"

    def latch(self, what):
        held = [(es, es.motion_queue) for _, es in self.on_extruder()]
        for es, _ in held:
            es.sync_to_extruder(None)
        LOG.append("%s following=%s" % (what, self.following()))
        for es, q in held:
            es.sync_to_extruder(q)

    def extrude(self, d, mm, latch=False):
        self.p.epos += mm
        on = [] if latch else [n for n, _ in self.on_extruder()]
        self.fil(d).extruder_moves(mm, "lane%d" % (d + 1) in on)

    def c_tc_latch_move(self, g):
        Indx.c_tc_latch_move(self, g)
        act = self.sv.get("active_tool", -1)
        if act >= 0:
            self.extrude(act, g.get_float("E"), latch=True)

    def c_indx_load_filament_feed(self, g):
        Indx.c_indx_load_filament_feed(self, g)
        t = self.sv["active_tool"]
        f = self.fil(t)
        if f.feed - f.tip < 0.5 * f.comp and not f.held:
            raise GError("filament load was not detected after 124.9 mm (0.0 J load energy)")
        f.held = True
        self.extrude(t, self.FEED)


def setup(afc_mod, saved=None, filaments=None, opts=None, units=None):
    """A printer with AFC (its real code), INDX's stand-ins and the bridge,
    started as Klipper does, AFC's PREP run. saved: save_variables before the
    start; filaments: {lane number: fn(filament)} before the start; units: what
    AFC saved of its lanes."""
    import indx_bridge
    del LOG[:]
    fc = configparser.RawConfigParser(strict=False)
    tmp = tempfile.mkdtemp(prefix="afc-test-")
    fc.read_string(CONFIG % {"var": os.path.join(tmp, "AFC.var")})
    with open(os.path.join(tmp, "AFC.var.unit"), "w") as h:
        json.dump(dict({"system": {}}, **(units or {})), h)
    p = RealPrinter(fc)
    for n in range(1, LANES + 1):
        f = p.world.filament(n)
        if filaments and n in filaments:
            filaments[n](f)
    root = RealConfig(p, fc, {}, "printer")
    api = fakes.Api(p)
    p.objects["indx_api"] = api
    sv = p.objects["save_variables"].allVariables
    sv.update(saved or {})
    indx = RealIndx(p)
    p.indx = indx
    for section in fc.sections():
        p.load_object(root, section)
    remap = Remap(p)
    p.objects["indx_remap"] = remap

    def save_variable(g):
        import ast
        sv[g.get("VARIABLE")] = ast.literal_eval(g.get("VALUE"))
    p.gcode.register_command("SAVE_VARIABLE", save_variable)
    p.spools_set = []

    def set_spool(g):
        p.spools_set.append((g.get_int("TOOL"), g.get_int("ID")))
        sv["t%d_spool" % g.get_int("TOOL")] = g.get_int("ID")
    p.gcode.register_command("INDX_SET_SPOOL", set_spool)
    p.objects["gcode_macro INDX_SET_SPOOL"] = fakes.Macro()
    o = {"lanes": ",".join("lane%d" % (i + 1) for i in range(LANES))}
    o.update(opts or {})
    b = indx_bridge.IndxBridge(fakes.Config(p, o))
    p.objects["indx_bridge"] = b
    for ev in ("klippy:mcu_identify", "klippy:connect", "klippy:ready"):
        p.send_event(ev)
    for f in p.world.filaments.values():
        f.settle()
    p.reactor.run()
    p.gcode.run_script("PREP")
    p.reactor.run()
    p.reactor.pause(p.reactor.monotonic() + 15.0)
    del LOG[:]
    return p, p.objects["AFC"], indx, remap, b
