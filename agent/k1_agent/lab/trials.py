"""
Experiments in the physics simulator: the same task many times, each time in a slightly different world, by one or
more models that all get exactly the same trials.

An experiment is a small JSON object, the same for the Lab (`k1-agent lab`) and the public showcase (showcase/sim.js),
which draw the same trials from it:

    {"version": 2, "name": "RST, board nudged", "scene": "sophia", "target": "rst", "trials": 10, "seed": 1,
     "vary": {"position_mm": 3, "angle_deg": 5}, "models": ["taught", "exact", "claude-code:claude-opus-5-6"],
     "prompt": "Press the button...", "max_cost_usd": 5, "at_once": 1}

models        taught  the arm repeats poses taught with the board (or block) in its usual place, blind
              exact   poses calculated from where it really is: the best that perfect sight could do
              others  an AI, named as for `k1-agent eval`: it gets `prompt` and drives the arm itself, in real time
vary          how far each thing may be from the ideal, in both directions, evenly spread: see VARY
max_cost_usd  no new AI trial starts once the run has cost this much
at_once       AI trials that run side by side, each in its own simulator

A press counts if the target button was pressed and no other. A pick counts if the block is off the table at the end.
Version 1 named one of taught | exact | ai as `who`; check() still reads it.

A suite is several tasks run as one benchmark, with the same models, trials and spending limit for all of them:

    {"version": 1, "name": "Quick check", "trials": 3, "seed": 1, "models": [...], "max_cost_usd": 10, "at_once": 1,
     "tasks": [{"name": "Press RST", "level": "medium", "scene": "sophia", "target": "rst", "vary": {...}}, ...]}

Each task becomes one experiment (suite_experiments), so everything above holds for it too.
"""
import math
import re

from k1_agent.sim import scene as sc
from k1_agent.sim import sophia
from k1_agent.sim.physics import APPROACH, COMMAND_PERIOD, COMMAND_STEPS, INWARD, PHYSICS_POSES, World, aim

VERSION, SUITE_VERSION = 2, 1
SCENES = {"sophia": list(sophia.BUTTONS), "tabletop": ["red_block"]}
BASELINES = ("taught", "exact")
MODEL = re.compile(r"^(claude-code|codex|anthropic|openai|gemini):[A-Za-z0-9][\w./@-]{0,99}$")
# the largest value each may have
VARY = {"position_mm": 40.0, "angle_deg": 45.0, "light": 0.9, "motors": 0.5, "friction": 1.0, "stylus_mm": 5.0}
MAX_TRIALS, MAX_AI_TRIALS, MAX_MODELS, MAX_AT_ONCE, MAX_TASKS = 500, 50, 8, 3, 20
DEFAULT_COST_USD = 5.0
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
    version = spec.get("version", VERSION if "models" in spec else 1)
    if version not in (1, VERSION):
        raise ExperimentError(f"this experiment has version {version!r}; this program knows version {VERSION}")
    name, scene, models = str(spec.get("name") or "").strip()[:80], spec.get("scene"), spec.get("models")
    if version == 1:
        who = spec.get("who", "taught")
        models = [spec.get("model") if who == "ai" else who]
    if not name:
        raise ExperimentError("give the experiment a name")
    if scene not in SCENES:
        raise ExperimentError(f"scene must be one of {', '.join(SCENES)}")
    target = spec.get("target") or SCENES[scene][0]
    if target not in SCENES[scene]:
        raise ExperimentError(f"target must be one of {', '.join(SCENES[scene])}")
    if not isinstance(models, list) or not models:
        raise ExperimentError("choose at least one model")
    for model in models:
        if model not in BASELINES and not (isinstance(model, str) and MODEL.match(model)):
            raise ExperimentError(f"{model!r} isn't a model; write provider:model, like claude-code:sonnet")
    if len(set(models)) != len(models) or len(models) > MAX_MODELS:
        raise ExperimentError(f"choose up to {MAX_MODELS} different models")
    vary = spec.get("vary") or {}
    if not isinstance(vary, dict) or set(vary) - set(VARY):
        raise ExperimentError(f"vary may hold {', '.join(VARY)}")
    ai = any(m not in BASELINES for m in models)
    clean = {"version": VERSION, "name": name, "scene": scene, "target": target,
             "trials": number(spec.get("trials", 20), 1, MAX_AI_TRIALS if ai else MAX_TRIALS, "trials", True),
             "seed": number(spec.get("seed", 1), 0, 1_000_000, "seed", True),
             "vary": {k: number(v, 0, VARY[k], k) for k, v in vary.items() if v}, "models": list(models)}
    if ai:
        clean["prompt"] = (str(spec.get("prompt") or "").strip() or PROMPTS[scene].format(target=target))[:2000]
        clean["max_cost_usd"] = number(spec.get("max_cost_usd", DEFAULT_COST_USD), 0.01, 1000, "the spending limit")
        clean["at_once"] = number(spec.get("at_once", 1), 1, MAX_AT_ONCE, "at once", True)
    return clean


SHARED_BY_TASKS = ("trials", "seed", "models", "max_cost_usd", "at_once")


def suite_experiments(suite: dict) -> list[dict]:
    """One checked experiment per task of a suite."""
    shared = {k: suite[k] for k in SHARED_BY_TASKS if k in suite}
    return [check({**{k: v for k, v in task.items() if k != "level"}, **shared, "version": VERSION,
                   "name": f"{task['name']} ({task['level']})" if task["name"] and task.get("level") else task["name"]})
            for task in suite["tasks"]]


def check_suite(suite: dict) -> dict:
    """A clean copy of a suite, or ExperimentError saying what is wrong with it."""
    if not isinstance(suite, dict):
        raise ExperimentError("a suite is a JSON object")
    if suite.get("version", SUITE_VERSION) != SUITE_VERSION:
        raise ExperimentError(f"this suite has version {suite['version']!r}; this program knows version {SUITE_VERSION}")
    name, tasks = str(suite.get("name") or "").strip()[:80], suite.get("tasks")
    if not name:
        raise ExperimentError("give the suite a name")
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= MAX_TASKS or not all(isinstance(t, dict) for t in tasks):
        raise ExperimentError(f"a suite needs 1 to {MAX_TASKS} tasks")
    tasks = [{**t, "name": str(t.get("name") or "").strip()[:60], "level": str(t.get("level") or "").strip()[:16]}
             for t in tasks]
    experiments = suite_experiments({**suite, "tasks": tasks})
    if len({e["name"] for e in experiments}) != len(tasks):
        raise ExperimentError("two tasks have the same name and level")
    clean = []
    for task, experiment in zip(tasks, experiments):
        prompt = str(task.get("prompt") or "").strip()[:2000]           # only if it isn't the standard one
        clean.append({"name": task["name"], "level": task["level"], **{k: experiment[k] for k in ("scene", "target", "vary")},
                      **({"prompt": prompt} if prompt else {})})
    return {"version": SUITE_VERSION, "name": name, **{k: experiments[0][k] for k in SHARED_BY_TASKS if k in experiments[0]},
            "tasks": clean}


# ---- a trial's world ----

def mulberry32(seed: int):
    """A small random generator that JavaScript can repeat exactly (showcase/sim.js)."""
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


def make_script(world: World, spec: dict, who: str) -> Script:
    """The moves for `spec` in `world`, whose change() for this trial has been made."""
    place = world.moved if who == "exact" else world.subject()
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


def run_practice(spec: dict, who: str, on_row=lambda row: None, cancelled=lambda: False, skip=()) -> list[dict]:
    """The trials by "taught" or "exact" (without those in `skip`), as fast as the computer can."""
    world, rows = World(sc.Scene.from_spec(spec["scene"]).objects), []
    for trial in range(spec["trials"]):
        if trial in skip:
            continue
        if cancelled():
            break
        row = {"trial": trial, "change": sample(spec, trial)}
        world.change(row["change"])
        world.place(PHYSICS_POSES["overview"]["joints"], 1.0)
        try:
            script = make_script(world, spec, who)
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
