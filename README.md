# INDX Bridge (unofficial): Box Turtle Feeding INDX Tools

*Not made or supported by Bondtech or the AFC project (Armored Turtle).*

A Klipper (Kalico) extension that lets an [AFC](https://github.com/AFCProject/AFC-Klipper-Add-On) Box Turtle feed Bondtech's INDX toolchanger, one lane per tool. INDX keeps doing every tool change, load and unload; AFC drives the lanes, with a buffer per lane keeping each lane in step with its tool's extruder.

- Assisted loading and unloading from the Box Turtle, from INDX's buttons or AFC's
- `INDX_BRIDGE_CALIBRATE`: measures each lane's path to its tool's gears and saves `dist_hub`
- Lanes stay still during INDX's latch moves; only the tool on the head has a synced lane
- INDX's spool join hears the Box Turtle's sensors
- AFC's spool ids go to INDX, whose print check then knows whether a spool has enough left (only with Spoolman, which is optional)
- An install check (`tools/check_compat.py`) to run after any INDX, AFC or Kalico update

**Status:** 0.3.14, early use on a printer. It runs on my Voron 2.4 with 4 tools and a 4-lane Box Turtle; the fixes that came out of that are in [CHANGELOG.md](CHANGELOG.md). The logic is also tested against stand-ins for Kalico, AFC and INDX, against AFC's own code (v1.3.0 and DEV), and against INDX's real `indx_remap.py` (beta.6, beta.7, beta.11, beta.12.1, beta.15 and the public INDX Suite beta). Go through the test plan in the guide before trusting it on your printer.

## Requirements

- **A buffer per lane, and one lane per tool.** Each lane needs its own buffer with an advance and a trailing switch (a TurtleNeck, or the [N3MI-DG Lane-Buffer](https://github.com/N3MI-DG/Lane-Buffer), which is what I use), and its own tube straight to its own tool. This is **not** for a stock Box Turtle with a hub that merges four lanes into one filament path.
- **INDX Suite on Kalico** (INDX's full install, not `--macros-only`): the public beta (`suite-beta` branch) is recommended; the closed betas beta.15 and older work.
- **AFC v1.3.0 or newer** (its normal install, main branch). Older AFC fails on current Kalico.

## Install

Read [the guide](docs/indx-bridge.md) first. Its install steps 1 to 5 (INDX, AFC, the buffers and the AFC settings) come before the bridge: the installer stops if INDX or AFC is not there. Then, on the printer:

```sh
git clone https://github.com/RyuNinja00/indx-bridge ~/indx-bridge
bash ~/indx-bridge/install.sh
```

and carry on with the guide from install step 8 (`[indx_bridge]` in `printer.cfg`, calibration and the test plan).

## Update

Read the new version's entry in [CHANGELOG.md](CHANGELOG.md) first, then:

```sh
cd ~/indx-bridge && git pull && bash install.sh
sudo systemctl restart klipper
```

## Files

| Path | What it is |
| --- | --- |
| `klipper_extras/indx_bridge.py` | The bridge (linked next to INDX's modules by the installer: Kalico's `klippy/plugins`, or `klippy/extras`) |
| `macros/indx_bridge.cfg` | Its registration with INDX and its settings card (linked into INDX's `indx/ext` folder) |
| `install.sh` | Installs, re-installs (`bash install.sh`) or removes (`bash install.sh remove`) |
| `tools/check_compat.py` | Checks the installed INDX, AFC and Kalico for everything the bridge relies on |
| `tests/` | Tests: `python3 tests/test_indx_bridge.py [path/to/indx_remap.py]` `python3 tests/test_real_afc.py <AFC folder>` (AFC's own code) and `python3 tests/test_check_compat.py` |
| `docs/indx-bridge.md` | The guide: design, install, settings, commands, test plan |
| `CHANGELOG.md` | What changed in each version, and what to do after updating |
| `HANDOFF.md` | Notes for whoever works on the bridge next: state, how to check a new INDX beta |
| `docs/spool-join-review.md`, `patches/` | Notes and a patch on INDX beta.5/beta.6 spool join bugs, fixed in beta.7 |

## License

GNU GPLv3, like Klipper, Kalico, AFC and INDX: see [LICENSE](LICENSE).
