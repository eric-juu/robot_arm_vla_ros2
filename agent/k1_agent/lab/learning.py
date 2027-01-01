"""
Can a model learn a task by itself? Each model goes through the same three steps, and nobody helps it:

    1 first tries   a fresh AI per try, an empty skill library
    2 practice      one AI may try, start again on new layouts, ask the simulator what really happened, and write skills
    3 tries again   a fresh AI per try, on the layouts of step 1, with only the skills that its own model wrote

Between 2 and 3 the Lab also runs the program that each model wrote by itself, without an AI, on layouts that nobody has
seen (`checks` of them). That says how good the program is, and how often it wrongly says it is done.

The practice layouts come from another seed than the tries', and the practising AI isn't told what the first tries did, so
a skill that only remembers its practice doesn't help. The skills never reach the real library.

A learning run is a JSON object:

    {"version": 1, "name": "Two buttons", "scene": "sophia", "target": "rst+sw1", "vary": {"position_mm": 5, "angle_deg": 5},
     "models": ["claude-code:claude-opus-5-6"], "tries": 3, "seed": 201, "practice_seed": 1, "learn_usd": 3,
     "learn_minutes": 30, "max_trial_usd": 0.75, "max_model_usd": 15, "max_cost_usd": 45, "at_once": 3}

max_model_usd (optional) is the most one model may cost in all three steps: what its tries can cost is kept in hand, and
practice gets what is left, up to learn_usd.

It is kept as ordinary runs (one for the first tries, one for the practice sessions, one per model for the tries again), so
everything the Lab shows of a trial works for them too.
"""
import argparse
import math
import os
import shutil
import threading
import time

import yaml

from k1_agent.client import StoppedByOperator
from k1_agent.lab import trials as tr
from k1_agent.lab.practice import PracticeDesk
from k1_agent.skills import SkillLibrary

VERSION = 1
TASKS = {"two-buttons": {"name": "Press two buttons in order", "scene": "sophia", "target": "rst+sw1",
                         "vary": {"position_mm": 5, "angle_deg": 5}},
         "chip": {"name": "Bring a frozen chip back", "scene": tr.CHIP_SCENE, "target": tr.CHIP,
                  "vary": {"position_mm": 5, "angle_deg": 5}},
         "stack": {"name": "Stack two blocks", "scene": "tabletop", "target": tr.STACK,
                   "vary": {"position_mm": 20, "angle_deg": 45}},
         "tower": {"name": "Build a tower of three blocks", "scene": "tower", "target": tr.TOWER,
                   "vary": {"position_mm": 15, "angle_deg": 45}},
         "row": {"name": "Take the tower apart into a row", "scene": "tower", "target": tr.ROW,
                 "vary": {"position_mm": 15, "angle_deg": 45}}}
LIMITS = {"tries": (3, 1, 20), "practice_seed": (1, 0, 99), "learn_usd": (3.0, 0.1, 100), "learn_minutes": (30, 1, 240),
          "checks": (20, 0, 100)}
LEAST_USD = 0.5                 # practice with less than this isn't worth starting
GRACE_MINUTES = 8               # after practice is over, to save the skill

LEARN = """You are practising a task in a simulator, to write down how it is done. Nobody helps you.

THE TASK
{task}

HOW IT WILL COUNT
Afterwards another AI gets this task. It knows nothing of this session: it only has the skills you save here. It has your
tools except the practice ones, the same saved poses (not the ones you save), {steps} motion steps, and one try on each of
several layouts you haven't seen. The simulator then decides whether the task was done.

WHAT YOU HAVE
- practice_new_layout: start again on a new layout, as often as you like. The layouts differ the way the real ones will.
- practice_check: what really happened on this layout. The other AI can't ask that.
- practice_program: try a program on 1 to 3 new layouts.
{record}- save_skill_draft: save a skill: a note, and a program if you have one, which the other AI can start with run_skill.
  Only what you save counts. Saving under the same name replaces it.
  If you save a program, let it do the whole task: it will also be run by itself, without an AI, on {checks} new layouts.
You have about {minutes} minutes and ${usd:.2f}. The session can end without warning, so save early and save again
whenever you have something better. Call done when your skill works reliably, or when you can't improve it.

"""
RESULT = """CHECK THE RESULT
On a real bench there is no simulator to ask. So a skill has to check its own result with what the other AI will have: the
camera, the joints, the gripper, and the board's console if there is a read_console tool. "I made the moves" is no evidence that the task is done. How to check is up to you.
- A program returns {{"task_done": True, False or None, "evidence": "what it measured"}}. True only if it measured that
  the whole task is done, False if it measured that it isn't, None if it can't tell.
- The note says how to check the result, and what to do if the task isn't done or nobody can tell.
Saying it is done when it isn't is worse than saying "not sure": the next step on the bench would build on it. We count
both how often the task is done and how often a skill or an AI wrongly says so.

"""
PROGRAMS = """PROGRAMS
A program defines `run(k1)`. It may `import math` and nothing else, and it can't see pictures, only measure them. Every
call returns a dict with "ok". What it prints comes back to you.
{api}"""
LEARN += RESULT + PROGRAMS

# The same practice when only a program counts (benchmarks): says so, and that giving up early costs points.
LEARN_PROGRAM = """You are practising a task in a simulator, to write a program that does it. Nobody helps you.

THE TASK
{task}

HOW IT WILL COUNT
Your program runs by itself, without an AI, once on each of {checks} layouts you haven't seen. It has {steps} motion steps and
the saved poses (not the ones you save). The simulator then decides whether the task was done. The score is how often it was.
Without a saved program the score is 0, whatever the note says. A program that works on some layouts beats none.
Doing the task yourself doesn't count either: the layout in front of you is only for practice.

WHAT YOU HAVE
- practice_new_layout: start again on a new layout, as often as you like. The layouts differ the way the real ones will.
- practice_check: what really happened on this layout. Your program can't ask that.
- practice_program: try a program on 1 to 3 new layouts.
{record}- save_skill_draft: save a skill: a note, and the program, which has to do the whole task. Only what you save counts. Saving
  under the same name replaces it.
You have about {minutes} minutes and ${usd:.2f}. They are there to be used: when something fails, find out why, change the program
and try it again. The session can end without warning, so save a program early, and again whenever you have a better one.
Call done when your saved program worked on at least 6 new layouts in a row, or when the time or the money is nearly used up.

""" + RESULT + PROGRAMS


WRITE = """You are to write a program with which a robot arm does a task. You can't try it: nothing here moves the arm. Nobody helps you.

THE TASK
{task}

HOW IT WILL COUNT
Your program runs by itself, without an AI, once on each of {checks} layouts you haven't seen. It has {steps} motion steps and
the saved poses. The simulator then decides whether the task was done.

WHAT YOU HAVE
- the camera and the measuring tools, for a look at one layout that differs from the others the way they differ among themselves.
- save_skill_draft: save a skill: a note, and the program, which has to do the whole task. Only what you save counts. Saving
  under the same name replaces it.
You have about {minutes} minutes and ${usd:.2f}. The session can end without warning, so save early. Call done when it is saved.

""" + RESULT + PROGRAMS

KNOWN = """

SKILLS FROM OTHER TASKS
The library has skills that were learned on other tasks: {names}. list_skills and read_skill show them, with their programs.
Use whatever helps. What you save has to work without them: a program can't start another skill, so copy what you need."""

RECORD = """- practice_steps and practice_step: the record of every step of your tries on a layout, by a program or by hand: what was
  called, what came back, where the arm was before and after, and the camera frame. Use them to find where a try went wrong.
"""


def check(spec: dict) -> dict:
    """A clean copy of a learning run's spec, or ExperimentError."""
    if not isinstance(spec, dict) or spec.get("version", VERSION) != VERSION:
        raise tr.ExperimentError("a learning run is a JSON object of version 1")
    spec = {**TASKS.get(spec.get("task"), {}), **{k: v for k, v in spec.items() if v is not None}}
    clean = {}
    for name, (default, low, high) in LIMITS.items():
        value, whole = spec.get(name, default), isinstance(default, int)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high or (whole and value != int(value)):
            raise tr.ExperimentError(f"{name} must be a number from {low:g} to {high:g}")
        clean[name] = int(value) if whole else float(value)
    if any(m in tr.BASELINES for m in spec.get("models") or []):
        raise tr.ExperimentError("saved poses and perfect sight can't learn; choose AI models")
    tries = tr.check({"max_trial_usd": 0.75, "max_cost_usd": 15.0, "seed": 201, **spec, "version": tr.VERSION, "trials": clean["tries"]})
    if tries["seed"] < 100:
        raise tr.ExperimentError("seeds up to 99 are for practice; take a higher one for the tries")
    each = spec.get("max_model_usd")
    if each is not None:
        least = 2 * tries["trials"] * tries["max_trial_usd"] + LEAST_USD
        if isinstance(each, bool) or not isinstance(each, (int, float)) or not least <= each <= 1000:
            raise tr.ExperimentError(f"the limit per model must be from {least:g} to 1000: that many tries can cost ${least - LEAST_USD:g}, "
                                     f"and practice needs ${LEAST_USD:g}")
        clean["max_model_usd"] = float(each)
    keep = ("name", "scene", "target", "vary", "models", "seed", "prompt", "max_trial_usd", "max_cost_usd", "at_once")
    return {"version": VERSION, **{k: tries[k] for k in keep}, **clean}


def tries_of(spec: dict, name: str, models: list[str], max_cost_usd: float) -> dict:
    """The experiment for a step of a learning run."""
    return tr.check({**{k: spec[k] for k in ("scene", "target", "vary", "seed", "prompt", "max_trial_usd", "at_once")},
                     "version": tr.VERSION, "name": f"{spec['name'][:50]}: {name}", "trials": spec["tries"], "models": models,
                     "max_cost_usd": max(0.01, max_cost_usd)})


def newest_program(folder: str, names: list[str]) -> str | None:
    """Of these skills in `folder`, the one whose program was saved last."""
    programs = [n for n in names if os.path.isfile(os.path.join(folder, n + ".py"))]
    return max(programs, key=lambda n: os.path.getmtime(os.path.join(folder, n + ".py")), default=None)


def on_workers(lab, scene: str, count: int, work) -> str:
    """Do `work(worker)` on several simulators side by side. Returns what broke, or ""."""
    broken = []

    def guarded(worker):
        try:
            work(worker)
        except Exception as e:
            broken.append(f"{type(e).__name__}: {e}"[:300])

    try:
        for _ in range(count):
            lab.add_worker(scene)
        threads = [threading.Thread(target=guarded, args=(w,), daemon=True) for w in lab.workers]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        lab.close_workers()
    return "; ".join(broken)


def practise(lab, spec: dict, run: str, worker, model: str, budget: float, extra: str = "", known: str | None = None, trial: int = 0,
             record: bool = False, write: bool = False, must_write: bool = False) -> dict:
    """One practice session, as `trial` of `run`; returns its row. `extra` is added to what the AI is told, and the skills
    in the folder `known` are there for it to read. `record`: it can look up every step of its tries. `write`: no practice at all, it only looks
    and writes a program. `must_write`: it is told that only a program counts."""
    from k1_agent.cli import build_task_runner, make_toolbox
    from k1_agent.evals.evaluate import parse_model
    from k1_agent.harnesses import CLIS, section
    from k1_agent.prompts import api_doc

    folder = lab.store.trial_dir(run, model, trial)
    shutil.rmtree(folder, ignore_errors=True)               # a session that broke off
    skills = SkillLibrary(os.path.join(folder, "skills"))
    if known:
        shutil.copytree(known, skills.root)
    else:
        os.makedirs(skills.root)
    desk = PracticeDesk(worker.sim, {"seed": spec["practice_seed"], "vary": spec["vary"], "target": spec["target"], "scene": spec["scene"]},
                        spec["learn_minutes"])
    worker.now = {"run": run, "task": "practice", "model": model, "trial": trial}
    config = {k: v for k, v in lab.config.items() if k != "config_path"}
    timeout = 60 * (spec["learn_minutes"] + GRACE_MINUTES)
    config.update(runs_dir=folder, skills_dir=skills.root, practice=None if write else {**desk.access, "record": record}, max_turns=400,
                  **tr.room(spec, config))
    for name, harness in CLIS.items():
        limit = {"max_budget_usd": budget} if harness.stops_at_cost else {}
        config[section(name)] = {**(config.get(section(name)) or {}), **limit, "timeout": timeout}
    path = os.path.join(folder, "config.yaml")
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(config, f)
    config["config_path"] = path
    args = argparse.Namespace(url=worker.sim.url, provider=None, model=None, profile="teach", allow_motion=not write,
                              allow_enable=False, max_steps=None, attempts=None)
    row = {"model": model, "trial": trial, "ok": False, "outcome": "broke off", "claimed": False, "said": "", "wall_s": 0.0,
           "cost_usd": None, "budget": budget, "skills": [], "layouts": []}
    began = time.monotonic()
    try:
        desk.new()
        worker.client.clear_stopped()
        worker.client.wait_for(lambda s: s.get("ready"), timeout=3.0, after_seq=worker.client.state_seq)
        task = (WRITE if write else LEARN_PROGRAM if must_write else LEARN).format(task=spec["prompt"], steps=config["max_steps"], minutes=spec["learn_minutes"], usd=budget, checks=spec["checks"], record=RECORD if record else "",
                            api=api_doc(make_toolbox(config, args, worker.client))) + extra
        run_task, _ = build_task_runner(config, args, worker.client, log=lambda text: None, spec=parse_model(model))
        result = run_task(task, "tools", worker.page.operator)
    except Exception as e:
        return {**row, "wall_s": round(time.monotonic() - began, 1),
                "error": "stopped" if lab._cancel.is_set() else f"{type(e).__name__}: {e}"[:300]}
    finally:
        desk.check()
        desk.close()
        worker.now = {}
    written = [s["name"] for s in skills.pending()]
    row.update(ok=bool(written), outcome=f"wrote {', '.join(written)}" if written else "wrote no skill", claimed=result.success,
               said=(result.summary or "")[:600], reason=result.reason, wall_s=round(time.monotonic() - began, 1),
               cost_usd=result.cost_usd, calls=result.llm_calls, skills=written, layouts=[] if write else desk.log)
    if result.reason in ("error", "stopped"):
        row.update(ok=False, error="stopped" if result.reason == "stopped" else (result.summary or "error")[:300])
    return row


def program_try(lab, spec: dict, run: str, worker, model: str, code: str, trial: int) -> dict | None:
    """A program on its own, without an AI, on layout `trial` of the spec's seed. None if somebody pressed STOP."""
    from k1_agent.primitives import Primitives
    from k1_agent.sandbox import jsonable
    from k1_agent.tools import ArmToolbox, program_said

    sim, client, config = worker.sim, worker.client, {**lab.config, **tr.room(spec, lab.config)}
    worker.now = {"run": run, "task": "its program, without AI", "model": model, "trial": trial}
    try:
        sim.poses.forget_saved()
        sim.reset(sim.start_pose, change=tr.sample(spec, trial))
        sim.controller.set_gripper(1.0)
        client.wait_for(lambda s: s.get("ready"), timeout=3.0, after_seq=client.state_seq)
        time.sleep(0.5)                         # a picture of the new layout
        prims = Primitives(client, allow_motion=True, max_steps=config["max_steps"], max_step_rad=config["max_step_rad"],
                           tolerance=config["tolerance"], move_timeout=config["move_timeout"])
        result = ArmToolbox(prims, None, program_timeout=config["program_timeout"]).run_program(code)
    except StoppedByOperator:
        return None
    finally:
        worker.now = {}
    with sim._lock:
        verdict = tr.judge(sim.world, spec)
    return {"trial": trial, "ok": verdict["ok"], "outcome": verdict["outcome"], "said": program_said(result.returned),
            "returned": str(jsonable(result.returned))[:300], "error": result.error}


class Learning:
    """Carries out (or goes on with) one learning run for a Lab."""

    def __init__(self, lab, key: str):
        self.lab, self.store, self.key = lab, lab.store, key
        self.spec = self.store.learning(key)["spec"]

    def about(self) -> dict:
        return self.store.learning(self.key)

    def spent(self, model: str | None = None) -> float:
        """So far, by one model or by all. A session that never told its cost counts with its limit."""
        about, total = self.about(), 0.0
        for run in [about["first"], *about["again"].values()]:
            total += sum(self.spec["max_trial_usd"] if r.get("cost_usd") is None and r.get("wall_s", 0) > 5 else r.get("cost_usd") or 0
                         for r in self.store.rows(run) if model in (None, r["model"]))
        return total + sum(r.get("budget") or 0 if r.get("cost_usd") is None else r["cost_usd"] for r in self.store.rows(about["practice"])
                           if model in (None, r["model"]))

    def left(self) -> float:
        return self.spec["max_cost_usd"] - self.spent()

    def run(self) -> dict:
        note = "stopped"
        try:
            note = self._first() or self._practice() or self._alone() or self._again()
        except Exception as e:
            note = f"broke off: {type(e).__name__}: {e}"[:300]
            raise
        finally:
            self.store.update_learning(self.key, note="stopped" if self.lab._cancel.is_set() else note, finished=not note and
                                       not self.lab._cancel.is_set())
        return {}

    def _tries(self, run: str) -> str:
        """Do what is left of a run of tries. Returns why it isn't complete, or ""."""
        self.store.update_run(run, experiment={**self.store.run(run)["experiment"], "max_cost_usd": max(0.01, round(
            self.left() + sum(r.get("cost_usd") or 0 for r in self.store.rows(run)), 4))})
        try:
            self.lab._run([run], lambda note: self.store.update_run(run, note=note))
        finally:
            self.lab.close_workers()
        result = self.store.run(run)
        return "" if result["done"] >= result["total"] else result["note"] or "stopped"

    def _first(self) -> str:
        return self._tries(self.about()["first"])

    # ---- practice ----

    def learned(self) -> dict:
        """model -> its finished practice session."""
        return {r["model"]: r for r in self.store.rows(self.about()["practice"]) if not r.get("error")}

    def _practice(self) -> str:
        first = {line["model"]: line for line in self.store.run(self.about()["first"])["models"]}
        todo = [m for m in self.spec["models"] if m not in self.learned()]
        for model in [m for m in todo if first[m]["ok"] == first[m]["trials"]]:
            self.store.add_row(self.about()["practice"], {"model": model, "trial": 0, "ok": True, "outcome": "not needed", "claimed": False,
                               "wall_s": 0.0, "cost_usd": 0.0, "skills": [], "layouts": []})
        todo = [m for m in todo if first[m]["ok"] < first[m]["trials"]]
        if not todo:
            return ""
        # what the tries again will probably cost stays in hand
        learners = {m for m, r in self.learned().items() if r["skills"]} | set(todo)
        again = sum(first[m]["cost_usd"] or 0 for m in learners if m not in self.about()["again"])
        budgets = dict.fromkeys(todo, min(self.spec["learn_usd"], (self.left() - again) / len(todo)))
        if self.spec.get("max_model_usd"):
            tries = self.spec["tries"] * self.spec["max_trial_usd"]
            budgets = {m: min(b, self.spec["max_model_usd"] - self.spent(m) - tries) for m, b in budgets.items()}
        if min(budgets.values()) < LEAST_USD:
            return f"paused before practice: too little is left of the spending limit of ${self.spec['max_cost_usd']:g}"
        errors, waiting, lock = {}, list(todo), threading.Lock()

        def work(worker):
            while not self.lab._cancel.is_set():
                with lock:
                    if not waiting:
                        return
                    model = waiting.pop(0)
                row = practise(self.lab, self.spec, self.about()["practice"], worker, model, math.floor(100 * budgets[model]) / 100)
                self.store.add_row(self.about()["practice"], row)
                if row.get("error"):
                    errors[model] = row["error"]

        broken = on_workers(self.lab, self.spec["scene"], min(self.spec["at_once"], len(todo)), work)
        if broken:
            errors["practice"] = broken
        return "; ".join(f"{m}: {e}" for m, e in errors.items())[:600]

    # ---- the programs alone: no AI, no costs ----

    def _alone(self) -> str:
        """Run each model's program on new layouts. With several programs, the one saved last."""
        spec, jobs, lock = self.spec, [], threading.Lock()
        for model, session in self.learned().items():
            folder = os.path.join(self.store.trial_dir(self.about()["practice"], model, 0), "skills", "pending")
            name = newest_program(folder, session["skills"])
            if name is None:
                continue
            with open(os.path.join(folder, name + ".py"), encoding="utf-8") as f:
                code = f.read()
            done = {r["trial"] for r in self.about().get("alone", {}).get(model, {}).get("rows", [])}
            jobs += [(trial, model, name, code) for trial in range(spec["checks"]) if trial not in done]
        jobs.sort(key=lambda job: job[0])
        if not jobs:
            return ""

        def work(worker):
            while not self.lab._cancel.is_set():
                with lock:
                    if not jobs:
                        return
                    trial, model, name, code = jobs.pop(0)
                row = program_try(self.lab, {**spec, "seed": spec["seed"] + 1}, self.about()["practice"], worker, model, code, trial)
                if row is None:
                    return
                with lock:
                    alone = self.about().get("alone", {})
                    mine = alone.get(model, {"program": name, "rows": []})
                    self.store.update_learning(self.key, alone={**alone, model: {**mine, "rows": [*mine["rows"], row]}})

        return on_workers(self.lab, spec["scene"], min(3, len(jobs)), work)

    # ---- tries again ----

    def _again(self) -> str:
        notes = []
        for model, session in self.learned().items():
            if not session["skills"] or self.lab._cancel.is_set():
                continue
            run = self.about()["again"].get(model)
            if run is None:
                run = self.store.new_run(tries_of(self.spec, "tries again", [model], self.left()), self.about()["versions"], learning=self.key)
                source = os.path.join(self.store.trial_dir(self.about()["practice"], model, 0), "skills", "pending")
                shutil.copytree(source, os.path.join(self.store.run_dir(run), "skills"))
                self.store.update_learning(self.key, again={**self.about()["again"], model: run})
            note = self._tries(run)
            if note:
                notes.append(f"{model}: {note}")
        return "; ".join(notes)[:600]
