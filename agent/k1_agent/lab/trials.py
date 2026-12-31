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
target        the button or block; "rst+sw1" is several buttons, each once and in that order;
              "red_on_blue" is a stack of two blocks; "red_on_blue_on_green" (scene "tower") one of three;
              "blocks_in_a_row" (scene "tower") starts with that tower standing, and ends with a row on the table;
              "rescue_chip" (scene "frozen-chip"): the board's chip hangs, or is healthy
max_trial_usd ends an AI trial that has cost this much (Claude Code only); no trial starts that could pass max_cost_usd
max_cost_usd  no new AI trial starts once the run has cost this much
at_once       AI trials that run side by side, each in its own simulator

A press counts if the target button was pressed and no other; several buttons count if exactly those were pressed, once
each, in order. A pick counts if the block is off the table at the end, a stack if the red block
stands on the blue one and the gripper has let go. A chip counts if it hung and runs again, with only RST pressed, or if it
was healthy and nobody pressed a button or loaded its program again.
Version 1 named one of taught | exact | ai as `who`; check() still reads it.

A suite is several tasks run as one benchmark, with the same models, trials and spending limit for all of them:

    {"version": 1, "name": "Quick check", "trials": 3, "seed": 1, "models": [...], "max_cost_usd": 10, "at_once": 1,
     "tasks": [{"name": "Press RST", "level": "medium", "scene": "sophia", "target": "rst", "vary": {...}}, ...]}

Each task becomes one experiment (suite_experiments), so everything above holds for it too.
"""
import math
import re

from k1_agent.harnesses import HARNESSES
from k1_agent.sim import scene as sc
from k1_agent.sim import sophia
from k1_agent.sim.physics import APPROACH, COMMAND_PERIOD, COMMAND_STEPS, INWARD, PHYSICS_POSES, World, aim

VERSION, SUITE_VERSION = 2, 1
BASELINES = ("taught", "exact")
MODEL = re.compile(rf"^({'|'.join(HARNESSES)}):[A-Za-z0-9][\w./@-]{{0,99}}$")
# the largest value each may have
VARY = {"position_mm": 40.0, "angle_deg": 45.0, "light": 0.9, "motors": 0.5, "friction": 1.0, "stylus_mm": 5.0}
MAX_TRIALS, MAX_AI_TRIALS, MAX_MODELS, MAX_AT_ONCE, MAX_TASKS = 500, 50, 8, 3, 20
DEFAULT_COST_USD = 5.0
SPEED = 0.5                     # rad/s, as `k1-agent sim`
GRIP_POINT = 0.100              # how far ahead of link6 the fingers hold a block, m (PHOTO_WRIST.grasp_offset)
PICK = {"above": 0.075, "at": 0.017}    # heights of that point over the table, m
STACK = "red_on_blue"           # a target of "tabletop": two blocks, and both lie somewhere else in every trial
TOWER = "red_on_blue_on_green"  # the target of "tower": three blocks, which all lie somewhere else in every trial
STACKS = {STACK: ("blue_block", "red_block"), TOWER: ("green_block", "blue_block", "red_block")}        # from the bottom up
ROW = "blocks_in_a_row"         # a target of "tower" too: the tower stands there at first, and has to be taken apart
BLOCKS = {**STACKS, ROW: STACKS[TOWER]}         # every target with several blocks -> its blocks
SCENES = {"sophia": list(sophia.BUTTONS), "tabletop": ["red_block"], "tower": [TOWER]}
CHIP = "rescue_chip"            # the target of "frozen-chip": the chip hangs and has to be brought back, or is fine and to be left alone
CHIP_SCENE = "frozen-chip"      # only in the Lab, not in the public showcase, which has no console
LAB_SCENES = {**SCENES, CHIP_SCENE: [CHIP]}
CHIP_BEATS, CHIP_HEALTHY = (5, 60), 0.3         # how far the chip has counted; how often it is healthy
BLOCK = 0.030                   # a block's edges, m
ON_TOP = {"xy": 0.015, "z": 0.005}      # how far a block's centre may be from its place on the one below, sideways and in height
ROW_START = (0.25, 0.0)         # where that tower stands, m, before the layout moves it
LAYER = 0.0302                  # how much higher every next block of a standing tower lies, m
IN_ROW = {"near": 0.045, "far": 0.120, "off": 0.015, "z": 0.005}       # the row: how far neighbours are apart, centre to centre; how far the
#                                 middle one may be off the line between the others; and any block off its height on the table
LIFTED = 0.035                  # a block's centre this high is off the table
PROMPTS = {"sophia": "Press the button {target} on the dev board once, using the stylus in the gripper. "
                     "Don't press any other button.",
           "sequence": "Press these buttons on the dev board, once each and in this order: {target}. Use the stylus in the "
                       "gripper, and don't press any other button. The board isn't always exactly where it was when the "
                       "poses were saved.",
           "stack": "Put the red block on top of the blue block, let go of it and move the gripper away, so that the red "
                    "block stays there.",
           "tower": "Build a tower of the three blocks: the green block at the bottom, the blue block on top of it, and the red "
                    "block on top of the blue one. Let go of it and move the gripper away, so that the tower stays there.",
           "row": "A tower of three blocks stands on the table: green at the bottom, blue on top of it, red on top of the blue "
                  "one. Take it apart and lay the blocks on the table in a straight row, with the blue block in the middle. "
                  "Neighbours should be about 8 cm apart, from centre to centre. The row may point in any direction. Let go of "
                  "the last block and move the gripper up and away.",
           CHIP_SCENE: "The chip on the dev board may have stopped. Find out. If it has, get it running again; the stylus in the "
                       "gripper can press the board's buttons. If it is running fine, leave it alone: press nothing and load "
                       "nothing. The board isn't always exactly where it was when the poses were saved.",
           "tabletop": "Pick up the red block and hold it above the table."}


class ExperimentError(ValueError):
    pass


def buttons(target: str) -> list[str]:
    """The buttons of a target on the Sophia Lake, in order."""
    return target.split("+")


def is_target(scene: str, target) -> bool:
    if scene == "sophia" and isinstance(target, str) and "+" in target:
        names = buttons(target)
        return len(set(names)) == len(names) and set(names) <= set(SCENES[scene])
    return target in LAB_SCENES[scene] or (scene, target) in (("tabletop", STACK), ("tower", ROW))


def standard_prompt(scene: str, target: str) -> str:
    if target == STACK:
        return PROMPTS["stack"]
    if target == ROW:
        return PROMPTS["row"]
    several = "+" in target
    return PROMPTS["sequence" if several else scene].format(target=", then ".join(buttons(target)) if several else target)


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
    if scene not in LAB_SCENES:
        raise ExperimentError(f"scene must be one of {', '.join(LAB_SCENES)}")
    target = spec.get("target") or LAB_SCENES[scene][0]
    if not is_target(scene, target):
        raise ExperimentError(f"target must be one of {', '.join(LAB_SCENES[scene])}")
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
        clean["prompt"] = (str(spec.get("prompt") or "").strip() or standard_prompt(scene, target))[:2000]
        clean["max_cost_usd"] = number(spec.get("max_cost_usd", DEFAULT_COST_USD), 0.01, 1000, "the spending limit")
        if spec.get("max_trial_usd") is not None:
            clean["max_trial_usd"] = number(spec["max_trial_usd"], 0.01, 1000, "the limit per trial")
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
    second = {}
    for key in ("second", "third")[:len(BLOCKS.get(spec.get("target"), (None,))) - 1]:
        w = [2 * draw() - 1 for _ in range(3)]
        second[key] = [w[0] * v["position_mm"] / 1000, w[1] * v["position_mm"] / 1000, math.radians(w[2] * v["angle_deg"])]
    if spec.get("target") == ROW:
        x, y = ROW_START
        second = {"lying": standing(BLOCKS[ROW], x + u[0] * v["position_mm"] / 1000, y + u[1] * v["position_mm"] / 1000,
                                    math.radians(u[2] * v["angle_deg"]))}
    if spec.get("target") == CHIP:
        low, high = CHIP_BEATS
        second = {"chip": {"beats": low + int(draw() * (high - low + 1)), "healthy": draw() < CHIP_HEALTHY}}
    return {**second, "x": u[0] * v["position_mm"] / 1000, "y": u[1] * v["position_mm"] / 1000,
            "yaw": math.radians(u[2] * v["angle_deg"]), "light": 1 + u[3] * v["light"],
            "motors": 1 + u[4] * v["motors"], "friction": 1 + u[5] * v["friction"],
            "stylus": [u[6] * v["stylus_mm"] / 1000, u[7] * v["stylus_mm"] / 1000]}


def standing(names, x: float, y: float, yaw: float) -> dict:
    """A straight tower of these blocks, from the bottom up, for World.change: {"lying": ...}."""
    return {name: [x, y, BLOCK / 2 + 0.0001 + LAYER * level, math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2)] for level, name in enumerate(names)}


def not_in_a_row(places) -> str:
    """What keeps three blocks at (x, y), in order, from being a straight row, or ""."""
    (ax, ay), (bx, by), (cx, cy) = places
    gaps = math.dist((ax, ay), (bx, by)), math.dist((bx, by), (cx, cy))
    length = math.dist((ax, ay), (cx, cy))
    if length <= max(gaps):
        return "the blue block isn't in the middle"
    if min(gaps) < IN_ROW["near"]:
        return "two blocks are too close together"
    if max(gaps) > IN_ROW["far"]:
        return "two neighbours are too far apart"
    off = abs((cx - ax) * (by - ay) - (cy - ay) * (bx - ax)) / length
    return "" if off <= IN_ROW["off"] else "the blocks aren't in a straight line"


# ---- the arm's moves ----

class Script:
    """Moves for the arm: [(joints, gripper, ticks to wait there)], one tick per command, every joint at SPEED like
    k1_web's controller. A function in place of the joints is something else to do: it is called once."""

    def __init__(self, start: list[float], moves: list[tuple]):
        self.moves, self.target, self.gripper = moves, list(start), moves[0][1]
        self._move = self._waited = 0

    @property
    def done(self) -> bool:
        return self._move >= len(self.moves)

    def tick(self) -> tuple[list[float], float]:
        if not self.done:
            goal, self.gripper, wait = self.moves[self._move]
            if callable(goal):
                goal()
                self._move += 1
                return self.target, self.gripper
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
    if world.board is not None:
        moves = []
        chip = spec["target"] == CHIP
        if chip and who == "exact" and world.board.works():             # it knows that nothing is wrong
            return Script(PHYSICS_POSES["overview"]["joints"], [(PHYSICS_POSES["overview"]["joints"], 0.0, 8)])
        for button in ["rst"] if chip else buttons(spec["target"]):
            poses = {}
            for name, height in APPROACH.items():
                x, y, z = sophia.to_world(place, *sophia.BUTTONS[button], sophia.BUTTON_TOP + height)
                inward = 1 - INWARD / math.hypot(x, y)
                poses[name] = aim(world.model, [x * inward, y * inward, z])
            moves += [(poses[name], 0.0, 8) for name in ("above", "near", "press", "near", "above")]
        if chip:
            moves.append((lambda: world.board.load_program(world.data.time), 0.0, 0))
    else:
        def over(place, *heights):
            x, y, _ = place["xyz"]
            turn = (place.get("yaw", 0.0) - math.atan2(y, x) + math.pi / 4) % (math.pi / 2) - math.pi / 4
            return [aim(world.model, [x, y, h], GRIP_POINT, roll=-turn) for h in heights]
        if spec["target"] == ROW:
            (x, y), yaw = ROW_START, 0.0
            if who == "exact":
                bottom = world.data.body(BLOCKS[ROW][0])
                x, y, yaw = *bottom.xpos[:2], 2 * math.atan2(bottom.xquat[3], bottom.xquat[0])
            tower, moves = {"xyz": [x, y, 0.0], "yaw": yaw}, []
            for level, step in ((2, 2), (1, 1)):        # red first, to the far end, then blue between them
                spot = {**tower, "xyz": [x, y - math.copysign(0.08 * step, y), 0]}
                above, at = over(tower, 0.072 + level * LAYER, 0.022 + level * LAYER)
                high, on = over(spot, 0.090, 0.027)
                moves += [(above, 1.0, 8), (at, 1.0, 8), (at, 0.0, 20), (above, 0.0, 10), (high, 0.0, 14), (on, 0.0, 14), (on, 1.0, 14),
                          (high, 1.0, 14)]
        elif spec["target"] in STACKS:
            where = {o["name"]: o for o in world.objects if o["kind"] == "block"}
            if who == "exact":
                where = {**where, place["name"]: place, **world.moved_blocks}
            bottom, *others = STACKS[spec["target"]]
            moves = []
            for level, name in enumerate(others):
                above, at = over(where[name], 0.090 + level * BLOCK, 0.022)
                high, on = over(where[bottom], 0.090 + level * BLOCK, 0.056 + level * BLOCK)
                moves += [(above, 1.0, 8), (at, 1.0, 8), (at, 0.0, 20), (above, 0.0, 10), (high, 0.0, 14), (on, 0.0, 14), (on, 1.0, 14),
                          (high, 1.0, 14)]
        else:
            above, at = over(place, PICK["above"], PICK["at"])
            moves = [(above, 1.0, 8), (at, 1.0, 8), (at, 0.0, 20), (above, 0.0, 14)]
    return Script(PHYSICS_POSES["overview"]["joints"], moves)


def room(spec: dict, config: dict) -> dict:
    """The moves and the time a program may take. The usual ones are enough for one block onto another; a tower gets them
    for every block that has to be moved, or the limit would decide instead of the skill."""
    times = max(1, len(BLOCKS.get(spec["target"], ())) - 1)
    return {name: config[name] * times for name in ("max_steps", "program_timeout")}


def judge(world: World, spec: dict) -> dict:
    """What came of a trial, from the world itself."""
    if spec["target"] == CHIP:
        board = world.board
        wrong = sorted({name for name in board.pressed()} - {"rst"})
        outcome = f"pressed {', '.join(wrong)}" if wrong else "disturbed a healthy chip" if board.disturbed() else "ok" if board.works() else \
            "still hangs" if board.frozen else "reset, but not loaded"
        return {"ok": outcome == "ok", "outcome": outcome, "bumps": board.bumps, "healthy": bool((board.history or {}).get("healthy"))}
    if world.board is not None:
        wanted = buttons(spec["target"])
        force = round(min(world.board.peak_force[b] for b in wanted), 1)
        if len(wanted) > 1:
            pressed = world.board.pressed()
            return {"ok": pressed == wanted, "outcome": "ok" if pressed == wanted else "pressed " + ", then ".join(pressed)
                    if pressed else "missed", "bumps": world.board.bumps, "force": force}
        presses = {k: n for k, n in world.board.presses.items() if n}
        wrong = sorted(set(presses) - {spec["target"]})
        outcome = f"pressed {', '.join(wrong)}" if wrong else "ok" if presses else "missed"
        return {"ok": outcome == "ok", "outcome": outcome, "bumps": world.board.bumps,
                "force": force}
    if spec["target"] == STACK:
        red, blue = (world.data.body(name).xpos for name in ("red_block", "blue_block"))
        off = math.hypot(red[0] - blue[0], red[1] - blue[1])
        if world.touches_gripper("red_block"):
            outcome = "still in the gripper" if red[2] > LIFTED else "on the table"
        elif off <= ON_TOP["xy"] and abs(red[2] - 1.5 * BLOCK) <= ON_TOP["z"]:
            outcome = "ok"
        else:
            outcome = "on the table"
        return {"ok": outcome == "ok", "outcome": outcome}
    if spec["target"] == TOWER:
        names = STACKS[TOWER]
        places, right = [world.data.body(name).xpos for name in names], 0
        for level, (x, y, z) in enumerate(places):
            below = places[max(level - 1, 0)]
            if math.hypot(x - below[0], y - below[1]) > ON_TOP["xy"] or abs(z - (level + 0.5) * BLOCK) > ON_TOP["z"]:
                break
            right += 1
        held = [name.split("_")[0] for name in names if world.touches_gripper(name)]
        outcome = f"{held[0]} still in the gripper" if held else "ok" if right == len(names) else \
            "only blue on green" if right == 2 else "no tower"
        return {"ok": outcome == "ok", "outcome": outcome}
    if spec["target"] == ROW:
        places = [world.data.body(name).xpos for name in BLOCKS[ROW]]
        held = [name.split("_")[0] for name in BLOCKS[ROW] if world.touches_gripper(name)]
        high = [name.split("_")[0] for name, place in zip(BLOCKS[ROW], places) if abs(place[2] - BLOCK / 2) > IN_ROW["z"]]
        outcome = f"{held[0]} still in the gripper" if held else f"{' and '.join(high)} not on the table" if high else \
            not_in_a_row([place[:2] for place in places]) or "ok"
        return {"ok": outcome == "ok", "outcome": outcome}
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
