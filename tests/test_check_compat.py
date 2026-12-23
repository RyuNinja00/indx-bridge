#!/usr/bin/env python3
# Tests for tools/check_compat.py: the checks that compare two installed
# pieces (AFC against Kalico). Builds small stand-in installs in a temp folder
# and reads the check's output lines.
#   python3 tests/test_check_compat.py
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK = os.path.join(HERE, "..", "tools", "check_compat.py")
fails = 0

OLD_CHELPER = "    struct stepper_kinematics *cartesian_stepper_alloc(char axis);\n"
NEW_CHELPER = "    struct stepper_kinematics *cartesian_stepper_alloc(double a_x, double a_y, double a_z);\n"
OLD_AFC = ("        self.stepper_kinematics = ffi_main.gc(\n"
           "            ffi_lib.cartesian_stepper_alloc(b'x'), ffi_lib.free)\n")
NEW_AFC = ("def _alloc_x_stepper_kinematics(ffi_main, ffi_lib):\n"
           "    if len(ffi_main.typeof(ffi_lib.cartesian_stepper_alloc).args) == 3:\n"
           "        p = ffi_lib.cartesian_stepper_alloc(1., 0., 0.)\n"
           "    else:\n"
           "        p = ffi_lib.cartesian_stepper_alloc(b'x')\n"
           "    return ffi_main.gc(p, ffi_lib.free)\n")


def run(chelper, afc_stepper, afc_version="1.3.0"):
    with tempfile.TemporaryDirectory() as d:
        k = os.path.join(d, "kalico")
        os.makedirs(os.path.join(k, "klippy", "chelper"))
        os.makedirs(os.path.join(k, "klippy", "extras"))
        with open(os.path.join(k, "klippy", "chelper", "__init__.py"), "w") as f:
            f.write(chelper)
        with open(os.path.join(k, "klippy", "extras", "AFC_stepper.py"), "w") as f:
            f.write(afc_stepper)
        with open(os.path.join(k, "klippy", "extras", "AFC.py"), "w") as f:
            f.write('AFC_VERSION="%s"\n' % afc_version)
        out = subprocess.run([sys.executable, "-I", CHECK, "--klipper", k, "--config", os.path.join(d, "cfg")],
                             capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if "cartesian_stepper_alloc" in line or "note  AFC " in line]


def check(name, ok, detail=""):
    global fails
    if ok:
        print("ok    " + name)
    else:
        fails += 1
        print("FAIL  %s: %s" % (name, detail))


lines = run(NEW_CHELPER, OLD_AFC, "1.2.20")
check("new Klipper motion setup, old AFC: FAIL telling to update AFC to 1.3.0",
      any(l.startswith("  FAIL") and "v1.3.0" in l for l in lines), lines)
lines = run(NEW_CHELPER, NEW_AFC)
check("new Klipper motion setup, AFC 1.3.0: ok",
      any(l.startswith("  ok") for l in lines) and not any(l.startswith("  FAIL") for l in lines), lines)
lines = run(OLD_CHELPER, OLD_AFC, "1.2.20")
check("old Klipper motion setup (Kalico today), old AFC: no line, nothing to fix",
      not any("cartesian_stepper_alloc" in l for l in lines), lines)
lines = run(OLD_CHELPER, NEW_AFC)
check("old Klipper motion setup, AFC 1.3.0: no line", not any("cartesian_stepper_alloc" in l for l in lines), lines)
check("the AFC version is named", any("note  AFC 1.3.0" in l for l in run(OLD_CHELPER, NEW_AFC)))



def run_afc(unit_src):
    """check_compat against a stand-in AFC_unit.py; the lines about arguments."""
    with tempfile.TemporaryDirectory() as d:
        k = os.path.join(d, "kalico")
        os.makedirs(os.path.join(k, "klippy", "extras"))
        with open(os.path.join(k, "klippy", "extras", "AFC_unit.py"), "w") as f:
            f.write(unit_src)
        out = subprocess.run([sys.executable, "-I", CHECK, "--klipper", k, "--config", os.path.join(d, "cfg")],
                             capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if "AFC requires" in line or "AFC's " in line]


V13 = ("class afcUnit:\n"
       "    def load_then_home(self, lane, distance, assist_active, endstop, gcmd):\n        pass\n"
       "    def lane_tool_unloaded(self, lane, gcmd):\n        pass\n")
OLD = ("class afcUnit:\n"
       "    def load_then_home(self, lane, distance, assist_active, endstop):\n        pass\n"
       "    def lane_tool_unloaded(self, lane):\n        pass\n")
NEXT = ("class afcUnit:\n"
        "    def load_then_home(self, lane, distance, assist_active, endstop, gcmd, *, purge_mode):\n        pass\n"
        "    def lane_tool_unloaded(self, lane, color, gcmd):\n        pass\n")
lines = run_afc(V13)
check("AFC v1.3.0's load_then_home(..., gcmd): the bridge passes it, no FAIL", not any("FAIL" in l for l in lines), lines)
lines = run_afc(OLD)
check("an older AFC without gcmd: no FAIL", not any("FAIL" in l for l in lines), lines)
lines = run_afc(NEXT)
check("an AFC requiring an argument the bridge does not pass: FAIL naming it",
      any("FAIL" in l and "load_then_home" in l and "purge_mode" in l for l in lines)
      and any("FAIL" in l and "lane_tool_unloaded" in l and "color" in l for l in lines), lines)



def run_scan(bridge_src):
    """check_compat's scan for AFC methods that require a context, against a
    stand-in AFC_lane.py and a stand-in bridge."""
    with tempfile.TemporaryDirectory() as d:
        k = os.path.join(d, "kalico")
        os.makedirs(os.path.join(k, "klippy", "extras"))
        with open(os.path.join(k, "klippy", "extras", "AFC_lane.py"), "w") as f:
            f.write("class AFCLane:\n"
                    "    def set_tool_loaded(self, normal_toolchange=False, *, gcmd):\n        pass\n"
                    "    def do_enable(self, enable):\n        pass\n")
        b = os.path.join(d, "bridge.py")
        with open(b, "w") as f:
            f.write(bridge_src)
        out = subprocess.run([sys.executable, "-I", CHECK, "--klipper", k, "--config", os.path.join(d, "cfg"), "--bridge", b],
                             capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if "command context" in line]


lines = run_scan("want.set_tool_loaded(normal_toolchange=True)\nlane.do_enable(True)\n")
check("a direct call to an AFC method that requires gcmd (0.3.9's set_tool_loaded): FAIL naming it",
      any("FAIL" in l and "set_tool_loaded" in l for l in lines), lines)
lines = run_scan("self._afc(want.set_tool_loaded, normal_toolchange=True)\nlane.do_enable(True)\n")
check("the same call through _afc(): ok", any(l.startswith("  ok") for l in lines) and not any("FAIL" in l for l in lines), lines)

# install.sh with no Kalico to be found: 0.3.14 ended without a word
INSTALL = os.path.join(os.path.dirname(CHECK), "..", "install.sh")
with tempfile.TemporaryDirectory() as d:
    env = {"HOME": d, "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    r = subprocess.run(["bash", INSTALL], capture_output=True, text=True, env=env, cwd=d)
    check("install.sh without a Kalico folder says so and stops", r.returncode == 1 and "No Klipper/Kalico found" in r.stdout, (r.returncode, r.stdout, r.stderr))

print("all ok" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
