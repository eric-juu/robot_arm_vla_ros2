"""
Experiments in the physics simulator: the same task many times, each time in a slightly different world.

An experiment is a small JSON object, the same for this module, the page (k1_agent.studio) and the public demo
(assets/demo), which draw the same trials from it:

    {"version": 1, "name": "RST, board nudged", "scene": "sophia", "target": "rst", "who": "taught",
     "trials": 20, "seed": 1, "vary": {"position_mm": 3, "angle_deg": 5, "motors": 0.1}}

who     taught  the arm repeats poses taught with the board (or block) in its usual place; it can't see it moved
        exact   poses calculated from where it really is: the best that perfect sight could do
        ai      a model gets `prompt` and drives the arm itself, in real time
vary    how far each thing may be from the ideal, in both directions, evenly spread: see VARY

A press counts if the target button was pressed and no other. A pick counts if the block is off the table at the end.
"""
import json
import math
import os
import re
import secrets
import threading
import time

from k1_agent import scene as sc
from k1_agent import sophia
from k1_agent.physics import APPROACH, COMMAND_PERIOD, COMMAND_STEPS, INWARD, PHYSICS_POSES, World, aim

VERSION = 1
SCENES = {"sophia": list(sophia.BUTTONS), "tabletop": ["red_block"]}
WHO = ("taught", "exact", "ai")
# the largest value each may have
VARY = {"position_mm": 40.0, "angle_deg": 45.0, "light": 0.9, "motors": 0.5, "friction": 1.0, "stylus_mm": 5.0}
MAX_TRIALS, MAX_AI_TRIALS = 500, 20
SPEED = 0.5                     # rad/s, as `k1-agent sim`
GRIP_POINT = 0.100              # how far ahead of link6 the fingers hold a block, m (PHOTO_WRIST.grasp_offset)
PICK = {"above": 0.075, "at": 0.017}    # heights of that point over the table, m
LIFTED = 0.035                  # a block's centre this high is off the table
PROMPTS = {"sophia": "Press the button {target} on the dev board once, using the stylus in the gripper. "
                     "Don't press any other button.",
           "tabletop": "Pick up the red block and hold it above the table."}


class ExperimentError(ValueError):
    pass


def check(spec: dict) -> dict:
    """A clean copy of an experiment, or ExperimentError saying what is wrong with it."""
    def number(value, low, high, what, whole=False):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        if not ok or not low <= value <= high or (whole and value != int(value)):
            raise ExperimentError(f"{what} must be a {'whole ' if whole else ''}number from {low:g} to {high:g}")
        return int(value) if whole else float(value)

    if not isinstance(spec, dict):
        raise ExperimentError("an experiment is a JSON object")
    if spec.get("version", VERSION) != VERSION:
        raise ExperimentError(f"this experiment has version {spec['version']!r}; this program knows version {VERSION}")
    name, scene, who = str(spec.get("name") or "").strip()[:80], spec.get("scene"), spec.get("who", "taught")
    if not name:
        raise ExperimentError("give the experiment a name")
    if scene not in SCENES:
        raise ExperimentError(f"scene must be one of {', '.join(SCENES)}")
    target = spec.get("target") or SCENES[scene][0]
    if target not in SCENES[scene]:
        raise ExperimentError(f"target must be one of {', '.join(SCENES[scene])}")
    if who not in WHO:
        raise ExperimentError(f"who must be one of {', '.join(WHO)}")
    vary = spec.get("vary") or {}
    if not isinstance(vary, dict) or set(vary) - set(VARY):
        raise ExperimentError(f"vary may hold {', '.join(VARY)}")
    clean = {"version": VERSION, "name": name, "scene": scene, "target": target, "who": who,
             "trials": number(spec.get("trials", 20), 1, MAX_AI_TRIALS if who == "ai" else MAX_TRIALS, "trials", True),
             "seed": number(spec.get("seed", 1), 0, 1_000_000, "seed", True),
             "vary": {k: number(v, 0, VARY[k], k) for k, v in vary.items() if v}}
    if who == "ai":
        clean["model"] = str(spec.get("model") or "")[:200]
        clean["prompt"] = (str(spec.get("prompt") or "").strip() or PROMPTS[scene].format(target=target))[:2000]
    return clean


# ---- a trial's world ----

def mulberry32(seed: int):
    """A small random generator that JavaScript can repeat exactly (assets/demo/sim.js)."""
    state = seed & 0xFFFFFFFF

    def draw() -> float:
        nonlocal state
        state = (state + 0x6D2B79F5) & 0xFFFFFFFF
        t = ((state ^ (state >> 15)) * (state | 1)) & 0xFFFFFFFF
        t ^= (t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296
    return draw


def sample(spec: dict, trial: int) -> dict:
    """How trial number `trial` (from 0) differs from the ideal world; World.change takes it."""
    draw = mulberry32(spec["seed"] * 1_000_003 + trial)
    u = [2 * draw() - 1 for _ in range(8)]      # always all eight, so that changing one setting leaves the others
    v = {k: spec["vary"].get(k, 0.0) for k in VARY}
    return {"x": u[0] * v["position_mm"] / 1000, "y": u[1] * v["position_mm"] / 1000,
            "yaw": math.radians(u[2] * v["angle_deg"]), "light": 1 + u[3] * v["light"],
            "motors": 1 + u[4] * v["motors"], "friction": 1 + u[5] * v["friction"],
            "stylus": [u[6] * v["stylus_mm"] / 1000, u[7] * v["stylus_mm"] / 1000]}


# ---- the arm's moves ----

class Script:
    """Moves for the arm: [(joints, gripper, ticks to wait there)], one tick per command, every joint at SPEED like
    k1_web's controller."""

    def __init__(self, start: list[float], moves: list[tuple]):
        self.moves, self.target, self.gripper = moves, list(start), moves[0][1]
        self._move = self._waited = 0

    @property
    def done(self) -> bool:
        return self._move >= len(self.moves)

    def tick(self) -> tuple[list[float], float]:
        if not self.done:
            goal, self.gripper, wait = self.moves[self._move]
            step = SPEED * COMMAND_PERIOD
            if self.target == list(goal):
                self._waited += 1
                if self._waited >= wait:
                    self._move, self._waited = self._move + 1, 0
            else:
                self.target = [g if abs(g - t) <= step else t + math.copysign(step, g - t)
                               for t, g in zip(self.target, goal)]
        return self.target, self.gripper


def make_script(world: World, spec: dict) -> Script:
    """The moves for `spec` in `world`, whose change() for this trial has been made."""
    place = world.moved if spec["who"] == "exact" else world.subject()
    if spec["scene"] == "sophia":
        poses = {}
        for name, height in APPROACH.items():
            x, y, z = sophia.to_world(place, *sophia.BUTTONS[spec["target"]], sophia.BUTTON_TOP + height)
            inward = 1 - INWARD / math.hypot(x, y)
            poses[name] = aim(world.model, [x * inward, y * inward, z])
        moves = [(poses[name], 0.0, 8) for name in ("above", "near", "press", "near", "above")]
    else:
        x, y, _ = place["xyz"]
        turn = (place.get("yaw", 0.0) - math.atan2(y, x) + math.pi / 4) % (math.pi / 2) - math.pi / 4
        above, at = (aim(world.model, [x, y, h], GRIP_POINT, roll=-turn) for h in (PICK["above"], PICK["at"]))
        moves = [(above, 1.0, 8), (at, 1.0, 8), (at, 0.0, 20), (above, 0.0, 14)]
    return Script(PHYSICS_POSES["overview"]["joints"], moves)


def judge(world: World, spec: dict) -> dict:
    """What came of a trial, from the world itself."""
    if world.board is not None:
        presses = {k: n for k, n in world.board.presses.items() if n}
        wrong = sorted(set(presses) - {spec["target"]})
        outcome = f"pressed {', '.join(wrong)}" if wrong else "ok" if presses else "missed"
        return {"ok": outcome == "ok", "outcome": outcome, "bumps": world.board.bumps,
                "force": round(world.board.peak_force[spec["target"]], 1)}
    height = float(world.data.body(spec["target"]).xpos[2])
    return {"ok": height > LIFTED, "outcome": "ok" if height > LIFTED else "not lifted"}


def run_practice(spec: dict, on_row=lambda row: None, cancelled=lambda: False) -> list[dict]:
    """All trials of a "taught" or "exact" experiment, as fast as the computer can."""
    world, rows = World(sc.Scene.from_spec(spec["scene"]).objects), []
    for trial in range(spec["trials"]):
        if cancelled():
            break
        row = {"trial": trial, "change": sample(spec, trial)}
        world.change(row["change"])
        world.place(PHYSICS_POSES["overview"]["joints"], 1.0)
        try:
            script = make_script(world, spec)
        except ValueError:
            rows.append({**row, "ok": False, "outcome": "out of reach"})
            on_row(rows[-1])
            continue
        while not script.done and not cancelled():
            world.target, world.gripper = script.tick()
            for _ in range(COMMAND_STEPS):
                world.step()
        if cancelled():
            break
        rows.append({**row, **judge(world, spec)})
        on_row(rows[-1])
    return rows


def likely_range(successes: int, trials: int) -> tuple[float, float]:
    """The 95% (Wilson) interval of a success rate: with few trials the true rate can be far from the measured one."""
    if not trials:
        return 0.0, 1.0
    z, p = 1.96, successes / trials
    middle, spread = p + z * z / (2 * trials), z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials))
    return max(0.0, (middle - spread) / (1 + z * z / trials)), min(1.0, (middle + spread) / (1 + z * z / trials))


def summary(rows: list[dict]) -> dict:
    ok = sum(r["ok"] for r in rows)
    low, high = likely_range(ok, len(rows))
    return {"ok": ok, "trials": len(rows), "low": round(low, 3), "high": round(high, 3)}


# ---- saved experiments and results ----

class Store:
    """experiments/<id>.json and results/<id>.json in one folder."""

    ID = re.compile(r"^[a-z0-9-]{1,64}$")

    def __init__(self, folder: str):
        self.folder = folder
        self._lock = threading.Lock()
        for kind in ("experiments", "results"):
            os.makedirs(os.path.join(folder, kind), exist_ok=True)

    def _path(self, kind: str, key: str) -> str:
        if not isinstance(key, str) or not self.ID.match(key):
            raise ExperimentError("no such experiment")
        return os.path.join(self.folder, kind, key + ".json")

    def _write(self, kind: str, key: str, data: dict):
        path = self._path(kind, key)
        with self._lock:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
            os.replace(path + ".tmp", path)

    def _read(self, kind: str, key: str) -> dict:
        try:
            with open(self._path(kind, key), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            raise ExperimentError(f"no such {kind[:-1]}") from None

    def _all(self, kind: str) -> list[dict]:
        found = []
        for name in os.listdir(os.path.join(self.folder, kind)):
            if name.endswith(".json"):
                try:
                    found.append({**self._read(kind, name[:-5]), "id": name[:-5]})
                except (ValueError, OSError):       # a damaged file doesn't hide the others
                    continue
        return found

    def experiments(self) -> list[dict]:
        return sorted(self._all("experiments"), key=lambda e: e.get("name", "").lower())

    def experiment(self, key: str) -> dict:
        return check(self._read("experiments", key))

    def save(self, spec: dict, key: str | None = None) -> str:
        spec = check(spec)
        if key is None:
            slug = re.sub(r"[^a-z0-9]+", "-", spec["name"].lower()).strip("-")[:40] or "experiment"
            key = f"{slug}-{secrets.token_hex(3)}"
        self._write("experiments", key, spec)
        return key

    def delete(self, kind: str, key: str):
        try:
            os.remove(self._path(kind, key))
        except FileNotFoundError:
            pass

    def add_result(self, spec: dict, rows: list[dict], note: str = "") -> str:
        key = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        self._write("results", key, {"experiment": spec, "finished": time.strftime("%Y-%m-%d %H:%M:%S"), "note": note,
                                     "summary": summary(rows), "rows": rows})
        return key

    def results(self) -> list[dict]:
        """Newest first, without their rows."""
        return [{k: v for k, v in r.items() if k != "rows"}
                for r in sorted(self._all("results"), key=lambda r: r["id"], reverse=True)]

    def result(self, key: str) -> dict:
        return {**self._read("results", key), "id": key}
