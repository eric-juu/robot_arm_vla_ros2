"""
The Sophia Lake (https://github.com/ucb-bar/Sophia-Lake) for the physics simulator: UC Berkeley's 100 x 55 mm bring-up
carrier board, as it sits on our bench: laid out as in rev. C1, in its printed case, with an Albatross chip card and its cables.

Coordinates are the board's own, in mm: x along the long edge from the USB side, y towards the edge with the headers.

Measured: the outline, and the centre of every button, LED and connector (the C1 pick-and-place file; they line up with
a photo of our board). The surface is that photo. Estimated from it: how far parts reach. Guessed: heights, and the
whole behaviour of the LEDs, which depends on the software in the FPGA and the chip:

    at the start    the card's three power LEDs and one red FPGA LED are on, the chip isn't running (as photographed)
    rst             the chip reboots: SoC LEDs off, all on for a moment, then one green
    fpga_rst        the FPGA LEDs go off, then the red one comes back
    sw1 .. sw4      toggle one SoC LED each while the chip runs;  sw8, sw9: one FPGA LED each

The buttons (Omron B3U-1000P) take 1.5 N. They travel a fraction of a millimetre, so they don't move here: a button
is pressed when the force on its plunger passes 1.5 N, and released once it has been below 0.5 N for 30 ms.

Serial log: on the real board each of the two USB sockets carries a serial port next to the debug link, one from the
chip ("soc") and one from the FPGA ("fpga"; C1 schematics, channel B of each FT2232H). Here both print what our own
software could print, which is a guess until there is some (CONSOLE):

    [    7.02] boot: chip started           after RST;  the FPGA says "ready" when it starts
    [    9.41] button sw1 pressed (3)       the chip's buttons sw1..sw4, the FPGA's sw8 and sw9, with a count
    [   10.02] alive 12                     every second, so that a silent port can be told from a quiet one

FAULTS are what an experiment can give the board, to see whether a check notices.

The "frozen-chip" scene gives the board the program HANGS, for the demo in which the arm rescues the chip (k1_agent.rescue).
It is closer to the real chip, which has nothing to start from by itself: the card connects neither its flash nor its
boot-select pin. So after RST the chip is silent until a debugger loads a program again (load_program):

    nothing happens until start(): the page has a button for it, so that nobody misses the beginning
    the program counts (alive 1, alive 2...), then reads memory over SerialTL. On the real chip such a read never
    finishes (a wire is missing in its package), so the core waits forever. The LEDs stay as they were
    load_program() fails while the core hangs. That is a guess: nobody has tried it on the real chip yet
    after RST it works, and loads a program without that read, which keeps counting
"""
import collections
import math
import os

import mujoco
import numpy as np

PHOTO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "sophia_lake.jpg")
PHOTO_X, PHOTO_Y, PHOTO_SCALE = (-25.0, 110.0), (-8.0, 72.0), 10       # the part of the plane it shows, px per mm
SIZE = (100.0, 55.0)
SURFACE = 12.0                      # the board's top above the table
BUTTONS = {"sw1": (60.706, 46.5), "sw2": (65.405, 46.5), "sw3": (70.104, 46.5), "sw4": (74.93, 46.5),
           "fpga_rst": (76.0603, 42.037), "rst": (7.239, 37.719), "sw8": (83.693, 45.72), "sw9": (87.884, 45.72)}
TURNED = ("sw8", "sw9")             # the buttons whose long side runs along y
BUTTON_TOP = 1.6
PLUNGER_RADIUS = 0.85
PRESS_FORCE, RELEASE_FORCE = 1.5, 0.5
SETTLE = 0.03                       # s without contact before a release, or the end of a bump, counts
SMOOTHING = 0.01                    # s: rigid contacts jitter, a real button's dome doesn't follow that
# each package holds a red and a green LED
LEDS = {"soc_a": (40.691, 43.485), "soc_b": (45.644, 43.485), "fpga_a": (91.999, 44.882), "fpga_b": (96.825, 44.882)}
RED, GREEN, OFF = (1.0, 0.18, 0.08), (0.45, 1.0, 0.15), (0.62, 0.62, 0.58)
# (x0, x1, y0, y1, bottom, top above the board): everything the tool could run into
RAISED = {
    "socket": (20.5, 96.0, 33.3, 40.0, 0.0, 5.2),
    "card": (22.2, 93.5, -1.0, 33.4, 3.0, 4.2),
    "chip": (63.4, 83.1, 6.7, 26.4, 4.2, 5.6),
    "card_header": (54.5, 58.7, 3.5, 19.0, 4.2, 12.7),
    "usb_soc": (-1.5, 9.0, 25.5, 34.5, 0.0, 3.3),
    "usb_fpga": (-1.5, 9.0, 8.5, 17.5, 0.0, 3.3),
    "usb_plug": (-24.0, -1.5, 7.5, 18.5, -1.5, 5.0),
    "power_header": (-2.0, 4.0, 39.4, 44.6, 0.0, 6.0),
    "gpio_header": (8.7, 39.6, 45.5, 66.0, 0.0, 6.5),
    "uart_i2c_headers": (39.8, 55.6, 45.4, 54.8, 0.0, 9.0),
    "pmod_1": (58.0, 73.4, 50.3, 70.0, 0.0, 6.5),
    "pmod_2": (76.0, 91.4, 50.3, 70.0, 0.0, 6.5),
}
CONSOLE = {"rst": ("soc", "boot"), "fpga_rst": ("fpga", "ready"),       # button -> the port and message that show it worked
           **{name: ("soc", name) for name in ("sw1", "sw2", "sw3", "sw4")}, **{name: ("fpga", name) for name in ("sw8", "sw9")}}
HEARTBEAT = 1.0                     # s between two "alive" lines
FAULTS = {
    "frozen": "the chip has stopped responding at the start; RST brings it back",
    "freezes": "the chip stops responding shortly after its second button press; RST brings it back",
    "dead_chip": "the chip never starts",
    "restarts": "the chip restarts by itself every few seconds",
    "unplugged": "nothing arrives from either serial port",
    **{f"broken_{name}": f"the board doesn't notice {name}" for name in BUTTONS},
}
HANGS = "hangs"                     # the only program there is, for a board's `program` in a scene
HANG_AFTER = 20                     # "alive" lines before it hangs
SILENT = 10.0                       # s it has hung when a trial of the Lab begins
SCREWS = [(4.0, 4.0), (4.0, 51.0), (96.0, 4.0), (96.0, 51.0)]


def to_world(obj: dict, x: float, y: float, height: float = 0.0) -> list[float]:
    """A point on the board (mm) in the arm's frame (m). `xyz` is the board's centre on the table; at yaw 0 its long
    edge runs across, the USB side to the left, so its labels are upright for the wrist camera."""
    along, across = (y - SIZE[1] / 2) / 1000, -(x - SIZE[0] / 2) / 1000
    c, s = math.cos(obj.get("yaw", 0.0)), math.sin(obj.get("yaw", 0.0))
    ox, oy, oz = obj["xyz"]
    return [ox + c * along - s * across, oy + s * along + c * across, oz + (SURFACE + height) / 1000]


def add_to(spec: mujoco.MjSpec, obj: dict, **contact):
    """Add the board to a MuJoCo spec, fixed to the table. `contact`: how its solid parts collide."""
    from PIL import Image

    photo = Image.open(PHOTO).convert("RGB")
    yaw = obj.get("yaw", 0.0) - math.pi / 2             # the board's x is the world's -y
    body = spec.worldbody.add_body(name="sophia", pos=to_world(obj, 0, 0),
                                   quat=[math.cos(yaw / 2), 0, 0, math.sin(yaw / 2)],
                                   mocap=True)          # fixed, but an experiment can put it somewhere else
    box, cylinder = mujoco.mjtGeom.mjGEOM_BOX, mujoco.mjtGeom.mjGEOM_CYLINDER

    def block(name, x0, x1, y0, y1, z0, z1, rgba=(0.06, 0.06, 0.07, 1), solid=True):
        body.add_geom(name=f"sophia/{name}", type=box, pos=[(x0 + x1) / 2000, (y0 + y1) / 2000, (z0 + z1) / 2000],
                      size=[(x1 - x0) / 2000, (y1 - y0) / 2000, (z1 - z0) / 2000], rgba=rgba,
                      **(contact if solid else {"contype": 0, "conaffinity": 0}))

    def picture(name, x0, x1, y0, y1, z):
        """The photo of that part, as a sheet just above it."""
        crop = photo.crop([round(v * PHOTO_SCALE) for v in
                           (x0 - PHOTO_X[0], PHOTO_Y[1] - y1, x1 - PHOTO_X[0], PHOTO_Y[1] - y0)])
        texture = spec.add_texture(name=name, type=mujoco.mjtTexture.mjTEXTURE_2D, width=crop.width,
                                   height=crop.height, nchannel=3)
        texture.data = crop.tobytes()
        material = spec.add_material(name=name, specular=0.1)
        material.textures[mujoco.mjtTextureRole.mjTEXROLE_RGB] = name
        body.add_geom(type=box, pos=[(x0 + x1) / 2000, (y0 + y1) / 2000, (z + 0.03) / 1000],
                      size=[(x1 - x0) / 2000, (y1 - y0) / 2000, 0.00003], material=name, contype=0, conaffinity=0)

    block("case", -3.0, 103.0, -3.0, 58.0, -SURFACE, -1.6)
    block("board", 0.0, SIZE[0], 0.0, SIZE[1], -1.6, 0.0)
    picture("board", 0.0, SIZE[0], 0.0, SIZE[1], 0.0)
    for name, (x0, x1, y0, y1, z0, z1) in RAISED.items():
        block(name, x0, x1, y0, y1, z0, z1, (0.85, 0.85, 0.85, 1) if name == "usb_plug" else (0.06, 0.06, 0.07, 1))
        picture(name, x0, x1, y0, y1, z1)
    for i, (x, y) in enumerate(SCREWS):
        body.add_geom(name=f"sophia/screw{i}", type=cylinder, pos=[x / 1000, y / 1000, 0.0015],
                      size=[0.00275, 0.0015, 0], rgba=[0.05, 0.05, 0.05, 1], **contact)
    for name, (x, y) in BUTTONS.items():
        a, b = (1.25, 1.5) if name in TURNED else (1.5, 1.25)
        block(f"{name}/housing", x - a, x + a, y - b, y + b, 0.0, BUTTON_TOP - 0.4, (0.75, 0.75, 0.72, 1))
        body.add_geom(name=f"sophia/{name}", type=cylinder, pos=[x / 1000, y / 1000, BUTTON_TOP / 2000],
                      size=[PLUNGER_RADIUS / 1000, BUTTON_TOP / 2000, 0], rgba=[0.03, 0.03, 0.03, 1], **contact)
    for name, (x, y) in LEDS.items():
        block(f"{name}/package", x - 1.6, x + 1.6, y - 1.35, y + 1.35, 0.0, 1.0, (0.8, 0.8, 0.76, 1))
        for color, dx in (("red", -0.7), ("green", 0.7)):
            material = spec.add_material(name=f"sophia/{name}/{color}", rgba=[*OFF, 1], specular=0.0)
            body.add_geom(type=cylinder, pos=[(x + dx) / 1000, y / 1000, 0.00055], size=[0.00062, 0.00055, 0],
                          material=material.name, contype=0, conaffinity=0)


class SophiaLake:
    """What the board does: watches the buttons and drives the LEDs of a model that `add_to` built."""

    def __init__(self, model: mujoco.MjModel, program: str | None = None):
        if program not in (None, HANGS):
            raise ValueError(f"the board has no program {program!r}, only {HANGS!r}")
        self.model = model
        self.program = program          # None: the chip starts by itself after RST, and nothing can be loaded
        self._plungers = {model.geom(f"sophia/{name}").id: name for name in BUTTONS}
        self._parts = {i: model.geom(i).name.split("/")[1] for i in range(model.ngeom)
                       if model.geom(i).name.startswith("sophia/") and not model.geom(i).name.endswith("/housing")
                       and i not in self._plungers}
        self._materials = {(led, color): model.material(f"sophia/{led}/{color}").id
                           for led in LEDS for color in ("red", "green")}
        self.faults: tuple = ()         # from FAULTS; takes effect at the next reset
        self.history: dict | None = None        # {"beats": 12, "healthy": False}: the chip has been at work before the reset (see _went_on)
        self.reset()

    def reset(self):
        self.serial = {port: collections.deque(maxlen=5000) for port in ("soc", "fpga")}       # (number, time, text)
        self._printed = 0
        self._beats = {"soc": 0, "fpga": 0}
        self._next_beat = HEARTBEAT
        self._heard = dict.fromkeys(BUTTONS, 0)             # presses the software noticed
        self.frozen = "frozen" in self.faults
        self.presses = dict.fromkeys(BUTTONS, 0)
        self._order: list[str] = []
        self.peak_force = dict.fromkeys(BUTTONS, 0.0)
        self.bumps = 0                  # separate times the tool ran into anything that isn't a button
        self.log: list[tuple[float, str]] = []
        self.running = False            # is the chip running its program?
        self._force = dict.fromkeys(BUTTONS, 0.0)
        self._down: dict = {}           # button -> when it was last held
        self._last_bump = -math.inf
        self._later: list[tuple] = []   # (time, what to do)
        self.lit = {("fpga_b", "red")} | ({("soc_a", "green")} if self.frozen else set())
        if "restarts" in self.faults:
            self._later = [(1.0, self._booted)]
        self._will_hang = self.program == HANGS
        self.waiting = self.program is not None         # for start()
        self._steps: dict[str, float] = {}              # what has happened in the frozen-chip experiment, and when
        self._why = ""                  # it failed
        self._uptime = 0.0              # how long the board was on before the reset
        if self.program and self.history:
            self._went_on(**self.history)
        self._show()

    def _went_on(self, beats: int, healthy: bool):
        """For the Lab's trials: the board has been on for a while. Its chip has counted to `beats`, and then hung, SILENT seconds ago,
        or it is healthy and goes on counting. The console shows it."""
        self.waiting = self._will_hang = False
        self.running, self.frozen = True, not healthy
        self.lit |= {("soc_a", "green")}
        self._uptime = 0.5 + beats * HEARTBEAT + (0 if healthy else SILENT)
        self._print("fpga", -self._uptime, "ready")
        self._print("soc", 0.5 - self._uptime, "boot: chip started")
        for beat in range(1, int(self._uptime / HEARTBEAT) + 1):
            for port in ("soc", "fpga"):
                if port == "fpga" or beat <= beats:
                    self._beats[port] = beat
                    self._print(port, 0.5 + beat * HEARTBEAT - self._uptime, f"alive {beat}")
                if port == "soc" and beat == beats and not healthy:
                    self._print(port, 0.5 + beat * HEARTBEAT - self._uptime, "reading memory over SerialTL")
        if not healthy:
            self._steps["froze"] = -SILENT

    def works(self) -> bool:
        """Does the chip run its program, or is it just starting it?"""
        return not self.frozen and (self.running or any(what == self._booted for _, what in self._later))

    def disturbed(self) -> bool:
        """Was a chip that ran fine reset, or its program loaded again?"""
        return "spoiled" in self._steps

    def start(self, now: float):
        """Begin the frozen-chip experiment: the program was just loaded, and runs."""
        if self.waiting:
            self.waiting = False
            self._later = sorted([*self._later, (now + 0.5, self._booted)], key=lambda item: item[0])

    def _step_done(self, name: str, now: float):
        if not self._steps.keys() & {"rescued", "failed", "spoiled"}:           # after the end nothing changes
            self._steps[name] = now

    def give_up(self, why: str, now: float):
        """Whoever was to rescue the chip can't."""
        self._why = self._why or why
        self._step_done("failed", now)

    def experiment(self, now: float) -> dict | None:
        """How far the frozen-chip experiment is, for the page. `phase` is what is going on, `done` what has happened."""
        if self.program is None:
            return None
        done = self._steps
        phase = "ready" if self.waiting else next(
            (phase for step, phase in (("rescued", "rescued"), ("failed", "failed"), ("spoiled", "spoiled"), ("loaded", "load"),
                                       ("rst", "load"), ("debugger", "press"), ("froze", "frozen")) if step in done), "running")
        end = next((done[step] for step in ("rescued", "failed") if step in done), now)
        return {"phase": phase, "done": list(done), "why": self._why, "freezes_in": max(HANG_AFTER - self._beats["soc"], 0),
                "frozen_for": round(end - done["froze"], 1) if "froze" in done else None}

    def _print(self, port: str, now: float, text: str):
        if "unplugged" not in self.faults:
            self._printed += 1
            self.serial[port].append((self._printed, round(self._uptime + now, 2), text))

    def read_serial(self, port: str, after: int = 0) -> list[tuple[int, float, str]]:
        """The lines a port has printed since line number `after`, each (number, time on the board, text)."""
        return [line for line in self.serial[port] if line[0] > after]

    def pressed(self) -> list[str]:
        """Every press since the reset, in order."""
        return list(self._order)

    def _show(self):
        for key, material in self._materials.items():
            on = key in self.lit
            self.model.mat_rgba[material] = [*((RED if key[1] == "red" else GREEN) if on else OFF), 1]
            self.model.mat_emission[material] = 1.0 if on else 0.0

    def step(self, data: mujoco.MjData):
        """Call after every physics step."""
        force = dict.fromkeys(BUTTONS, 0.0)
        bumped, wrench = None, np.zeros(6)
        for i in range(data.ncon):
            pair = (data.contact.geom1[i], data.contact.geom2[i])
            name = self._plungers.get(pair[0]) or self._plungers.get(pair[1])
            if name:
                mujoco.mj_contactForce(self.model, data, i, wrench)
                force[name] += wrench[0]
            else:
                bumped = bumped or self._parts.get(pair[0]) or self._parts.get(pair[1])
        if bumped:
            if data.time - self._last_bump > SETTLE:
                self.bumps += 1
                self._note(data.time, f"bumped into {bumped}")
            self._last_bump = data.time
        for name, newtons in force.items():
            self._force[name] += (newtons - self._force[name]) * self.model.opt.timestep / SMOOTHING
            newtons = self._force[name]
            self.peak_force[name] = max(self.peak_force[name], newtons)
            if newtons >= PRESS_FORCE and name not in self._down:
                self.presses[name] += 1
                self._order.append(name)
                self._pressed(name, data.time)
                self._down[name] = data.time
            elif name in self._down:
                if newtons >= RELEASE_FORCE:
                    self._down[name] = data.time
                elif data.time - self._down[name] > SETTLE:
                    del self._down[name]
        if data.time >= self._next_beat:
            self._next_beat += HEARTBEAT
            for port, on in (("soc", self.running and not self.frozen), ("fpga", ("fpga_b", "red") in self.lit)):
                if on:
                    self._beats[port] += 1
                    self._print(port, data.time, f"alive {self._beats[port]}")
                    if port == "soc" and self._will_hang and self._beats[port] == HANG_AFTER:
                        self._print(port, data.time, "reading memory over SerialTL")
                        self._note(data.time, "chip hangs: the read never finishes")
                        self.frozen = True
                        self._step_done("froze", data.time)
                    if port == "soc" and "loaded" in self._steps and self._beats[port] == 2:
                        self._step_done("rescued", data.time)
        while self._later and self._later[0][0] <= data.time:
            self._later.pop(0)[1](data.time)
            self._show()

    def _note(self, now: float, text: str):
        self.log.append((round(now, 2), text))

    def _pressed(self, name: str, now: float):
        self._note(now, f"{name} pressed")
        if f"broken_{name}" in self.faults:
            return
        if name == "rst":
            self.running = self.frozen = False
            self._drop("soc")
            later = [item for item in self._later if item[1] == self._fpga_ready]
            if self.program:
                self._note(now, "chip waits for a program")
                if not self.waiting:
                    self._step_done("rst" if "froze" in self._steps else "spoiled", now)
                    if "rescued" not in self._steps:
                        self._steps.pop("loaded", None)         # a second try
            elif "dead_chip" not in self.faults:
                later += [(now + 0.5, self._all_on), (now + 1.0, self._booted)]
            self._later = sorted(later, key=lambda item: item[0])
        elif name == "fpga_rst":
            self._drop("fpga")
            self._later = sorted([*self._later, (now + 1.0, self._fpga_ready)], key=lambda item: item[0])
        elif name in ("sw8", "sw9"):
            self.lit ^= {("fpga_a", "red" if name == "sw8" else "green")}
            self._hear("fpga", name, now)
        elif self.running and not self.frozen:
            led = {"sw1": ("soc_a", "red"), "sw2": ("soc_a", "green"),
                   "sw3": ("soc_b", "red"), "sw4": ("soc_b", "green")}
            self.lit ^= {led[name]}
            self._hear("soc", name, now)
            if "freezes" in self.faults and sum(self._heard[b] for b in led) == 2:
                self.frozen = True
        self._show()

    def load_program(self, now: float) -> str | None:
        """A debugger loads the program without the bad read and starts it. Returns why that failed, or None."""
        if self.program is None:
            return "no program can be loaded on this board"
        if self.waiting:
            return "the experiment has not started"
        if self.frozen:
            self._note(now, "loading failed: the core hangs")
            self._step_done("debugger", now)
            return "the debugger could not halt the core: timed out"
        self._note(now, "program loaded")
        self._step_done("loaded" if "froze" in self._steps else "spoiled", now)
        self._will_hang = self.running = False
        self._drop("soc")
        self._later = sorted([*(item for item in self._later if item[1] == self._fpga_ready), (now + 0.5, self._booted)],
                             key=lambda item: item[0])
        self._show()
        return None

    def _hear(self, port: str, name: str, now: float):
        self._heard[name] += 1
        self._print(port, now, f"button {name} pressed ({self._heard[name]})")

    def _drop(self, prefix: str):
        self.lit = {key for key in self.lit if not key[0].startswith(prefix)}

    def _all_on(self, now: float):
        self.lit |= {key for key in self._materials if key[0].startswith("soc")}

    def _booted(self, now: float):
        self._drop("soc")
        self.lit |= {("soc_a", "green")}
        self.running = True
        self._beats["soc"] = 0
        self._note(now, "chip booted")
        self._print("soc", now, "boot: chip started")
        if "restarts" in self.faults:
            self._later = sorted([*self._later, (now + 3.0, self._booted)], key=lambda item: item[0])

    def _fpga_ready(self, now: float):
        self.lit |= {("fpga_b", "red")}
        self._beats["fpga"] = 0
        self._note(now, "FPGA ready")
        self._print("fpga", now, "ready")

    def status(self) -> dict:
        return {"presses": dict(self.presses), "peak_force": {k: round(v, 1) for k, v in self.peak_force.items()},
                "bumps": self.bumps, "lit": sorted(f"{led} {color}" for led, color in self.lit),
                "chip": "hangs" if self.frozen and self.program else "running" if self.running else "not running",
                "console": [text for _, _, text in list(self.serial["soc"])[-4:]], "log": self.log[-6:]}
