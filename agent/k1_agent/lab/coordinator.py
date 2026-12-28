"""
Jobs: from an instruction to a finished task, without a person, in the simulator only.

    an AI tries -> it works: done
                -> it keeps failing: an AI practises and writes a skill -> the skill passes a test without AI: try again
                                                                        -> it doesn't: practise once more
                -> it had a skill that passed: practise again with what went wrong, once
                -> the board or the setup looks broken, or nothing helps: ask a person

One AI may do the work and another one practise (`model` and `teacher`): a skill that a strong model worked out can be used
by a cheap one.

The coordinator is this code, not an AI, so what happens next always follows the rules below. It decides from what a
real bench would know: whether the AI says it is done, and a witness, which is what the board printed (Console) or
what the camera sees (Camera). The simulator's truth about an
attempt ("ok" in its row) is only written down beside that. Practice and the skill's test may use the truth: they
happen in the simulator on a real bench too.

    done                the AI says so, and the witness confirms it: the board reported exactly the wanted buttons, once each
                        and in order; or two views show the blocks standing on each other in the right order
    practise            `attempts` failures in a row, and nothing wrong with the setup
    accept a skill      its program does the task on ACCEPT of `checks` new layouts, without one false "done"
    practise again      an accepted skill failed `attempts` times in a row here: whoever practises gets the reports
    ask a person        the setup looks broken; or skills keep failing here though REPAIRED of them passed the test;
                        or `rounds` practice sessions weren't enough

Accepted skills go to the library of learned skills (Store.learned), which only jobs in the simulator read. They never
enter agent/skills, so nothing that a person hasn't approved can reach a real arm.
"""
import math
import os
import shutil
import threading
import time

from k1_agent import bench, blocks
from k1_agent.lab import learning as ln
from k1_agent.lab import trials as tr
from k1_agent.primitives import Primitives
from k1_agent.skills import SkillLibrary, parse
from k1_agent.sim import sophia

VERSION = 1
AWAY = "blue_away"
# task (of learning.TASKS) -> what an experiment can break in it, to see whether the coordinator notices
TASKS = {"two-buttons": sophia.FAULTS, "stack": {AWAY: "the blue block lies out of reach"},
         "tower": {AWAY: "the blue block lies out of reach"}}
ACCEPT = 0.9
REPAIRED = 2                    # so many accepted skills failing in one job: then it is probably the bench, not the skill
# name: (default, lowest, highest)
LIMITS = {"attempts": (2, 1, 5), "rounds": (3, 1, 5), "checks": (20, 5, 100), "practice_seed": (11, 1, 90),
          "learn_usd": (8.0, 0.5, 100), "learn_minutes": (60, 1, 240)}
RUNNING, PAUSED, DONE, PERSON = "running", "paused", "done", "needs a person"

WHY = """

WHY YOU ARE PRACTISING
The task failed {failed} on the bench, each time with a fresh AI. What they reported:
{reports}

WHEN YOUR SKILL IS ACCEPTED
Only a skill with a program can be accepted. The program runs alone on {checks} new layouts. It has to do the task on at least
{need} of them, and must never say it is done when it isn't."""
AGAIN = """

AN EARLIER SKILL
You can read the skill {name} with read_skill. {result} Find out why, and save a better one, under the same name or another."""


def needed(checks: int) -> int:
    return math.ceil(ACCEPT * checks)


def check(spec: dict) -> dict:
    """A clean copy of a job, or ExperimentError."""
    if not isinstance(spec, dict) or spec.get("version", VERSION) != VERSION:
        raise tr.ExperimentError("a job is a JSON object of version 1")
    if spec.get("task") not in TASKS:
        raise tr.ExperimentError(f"task must be one of {', '.join(TASKS)}")
    clean = {}
    for name, (default, low, high) in LIMITS.items():
        value = spec.get(name)
        value, whole = default if value is None else value, isinstance(default, int)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high or (whole and value != int(value)):
            raise tr.ExperimentError(f"{name} must be a number from {low:g} to {high:g}")
        clean[name] = int(value) if whole else float(value)
    fault = spec.get("fault") or ""
    if fault and fault not in TASKS[spec["task"]]:
        raise tr.ExperimentError(f"a fault of this task is one of {', '.join(TASKS[spec['task']])}")
    task = ln.TASKS[spec["task"]]
    tries = tr.check({"seed": 301, "max_trial_usd": 1.0, "max_cost_usd": 15.0, "vary": task["vary"],
                      **{k: spec[k] for k in ("seed", "max_trial_usd", "max_cost_usd", "vary", "prompt") if spec.get(k) is not None},
                      "version": tr.VERSION, "name": task["name"], "scene": task["scene"], "target": task["target"],
                      "models": [spec.get("model")], "trials": clean["attempts"] * (clean["rounds"] + 1)})
    if spec["model"] in tr.BASELINES:
        raise tr.ExperimentError("saved poses and perfect sight can't learn; choose an AI model")
    teacher = spec.get("teacher") or spec["model"]
    if teacher in tr.BASELINES or not isinstance(teacher, str) or not tr.MODEL.match(teacher):
        raise tr.ExperimentError(f"{teacher!r} can't practise; choose an AI model")
    if tries["seed"] < 100:
        raise tr.ExperimentError("seeds up to 99 are for practice; take a higher one for the job")
    if tries["max_cost_usd"] < tries["max_trial_usd"]:
        raise tr.ExperimentError("the spending limit is less than one attempt may cost")
    keep = ("name", "scene", "target", "vary", "seed", "prompt", "max_trial_usd", "max_cost_usd")
    return {"version": VERSION, "task": spec["task"], "model": spec["model"], "teacher": teacher, **{k: tries[k] for k in keep}, **clean,
            "fault": fault, "start_empty": bool(spec.get("start_empty"))}


def attempts_of(spec: dict) -> dict:
    """The experiment that holds a job's attempts."""
    return tr.check({**{k: spec[k] for k in ("scene", "target", "vary", "seed", "prompt", "max_trial_usd", "max_cost_usd")},
                     "version": tr.VERSION, "name": f"{spec['name'][:50]}: attempts", "models": [spec["model"]],
                     "trials": spec["attempts"] * (spec["rounds"] + 1)})


# ---- what the board says ----

def reported(lines: list[dict]) -> list[str]:
    """The buttons the board reported, in order. A start of the chip or the FPGA counts as its reset button."""
    return [name for line in lines for name in bench.heard({line["port"]: [line["text"]]})]


def told(row: dict) -> str:
    """How an attempt ended for the AI. One that was cut off never got to say anything about the task."""
    cut = {"budget": "at its spending limit", "timeout": "when its time ran out", "max_turns": "when its turns ran out"}
    if row["claimed"]:
        return "the AI said done"
    if row.get("reason") in cut:
        return f"the AI was cut off {cut[row['reason']]}, before it said whether it was done"
    return "the AI ended without saying whether it was done" if row.get("reason") == "no_done" else "the AI said not done"


def setup_before(lines: list[dict]) -> str:
    """What is wrong with the board while nobody has touched it yet, from what it printed in the last seconds, or ""."""
    if not any(bench.alive([line["text"]]) for line in lines):
        return "nothing arrives from the board's console: check its power and the USB cables"
    if reported(lines):
        return "the board reports buttons or restarts though nothing touches it"
    return ""


def setup_after(before: list[dict], lately: list[dict]) -> str:
    """The same after an attempt: `before` is what it had printed when the arm was finished, `lately` what came since."""
    if not any(bench.alive([line["text"]]) for line in lately):
        return "the board's console went silent: check its power and the USB cables"
    if reported(lately):
        return "the board reports buttons or restarts though nothing touches it"
    if "rst" in reported(before) and not any(bench.alive([line["text"]]) for line in lately if line["port"] == "soc"):
        return "the chip started but then stopped responding"
    return ""


class Console:
    """The witness of the dev board's buttons: what the board printed."""

    def __init__(self, worker, wanted: list[str]):
        self.worker, self.wanted = worker, wanted

    def _lines(self) -> list[dict]:
        return self.worker.client.console(10_000) or []

    def before(self) -> str:
        """What keeps the AI from starting, or ""."""
        time.sleep(bench.WATCH)
        return setup_before(self._lines())

    def after(self) -> dict:
        """{confirmed, saw, setup: what is wrong with the bench, or ""}"""
        before = self._lines()
        time.sleep(bench.WATCH)
        lately = self._lines()[len(before):]
        names = reported(before + lately)
        confirmed = names == self.wanted
        return {"confirmed": confirmed, "saw": f"the board reported {', then '.join(names) or 'no button'}",
                "setup": "" if confirmed else setup_after(before, lately)}


class Camera:
    """The witness of the stacked blocks: the wrist camera, from two places above them. A failed try leaves the blocks
    where they are; the next one starts from there."""

    def __init__(self, worker, wanted):
        self.worker = worker
        self.look = blocks.StackCheck(Primitives(worker.client, allow_motion=True, max_steps=1_000_000),
                                      tuple(name.split("_")[0] for name in wanted))

    def before(self) -> str:
        return self.look.missing()

    def after(self) -> dict:
        found = self.look.look_at_stack()
        if found["result"] != bench.WORKED:
            held = self.look.tidy()
            time.sleep(1.0)                     # until nothing rolls or falls any more
            if held and found["result"] == bench.UNKNOWN:           # now nothing is in the way of the camera
                found = self.look.look_at_stack()
        return {"confirmed": found["result"] == bench.WORKED, "unsure": found["result"] == bench.UNKNOWN,
                "saw": f"the camera check says: {found['why']}", "setup": "", "lying": self.worker.sim.lying()}


class Job:
    """Carries out (or goes on with) one job for a Lab. What to do next is worked out from what is saved, so a job that
    was stopped, or that hit a limit, goes on where it was."""

    def __init__(self, lab, key: str):
        self.lab, self.store, self.key = lab, lab.store, key
        self.spec = self.store.job(key)["spec"]
        self.model, target = self.spec["model"], self.spec["target"]
        self.teacher = self.spec.get("teacher") or self.model           # jobs from before there were two
        self.wanted = tr.STACKS.get(target) or tr.buttons(target)

    def about(self) -> dict:
        return self.store.job(self.key)

    def say(self, kind: str, text: str, **more):
        """A line in the job's log."""
        self.store.update_job(self.key, log=[*self.about()["log"], {"at": time.strftime("%H:%M"), "kind": kind, "text": text, **more}])

    def left(self) -> float:
        """What may still be spent. A session that never told its cost counts with its limit."""
        about = self.about()
        spent = sum(self.spec["max_trial_usd"] if r.get("cost_usd") is None and r.get("wall_s", 0) > 5 else r.get("cost_usd") or 0
                    for r in self.store.rows(about["attempts"]))
        spent += sum(r.get("budget") or 0 if r.get("cost_usd") is None else r["cost_usd"]
                     for turn in about["rounds"] for r in self.store.rows(turn["practice"]))
        return self.spec["max_cost_usd"] - spent

    def run(self) -> dict:
        status, note = PAUSED, "broke off"
        self.store.update_job(self.key, status=RUNNING, note="")
        try:
            end = None
            while end is None and not self.lab._cancel.is_set():
                end = self._next()
            status, note = (PAUSED, "stopped") if self.lab._cancel.is_set() and (end is None or end[0] == PAUSED) else end
            if status != PAUSED:
                self.say(status, note)
        except Exception as e:
            note = f"broke off: {type(e).__name__}: {e}"[:300]
            raise
        finally:
            self.store.update_job(self.key, status=status, note=note)
        return {}

    def _next(self) -> tuple[str, str] | None:
        """Take one step. None to go on, or how the job ends: (status, why)."""
        rounds = self.about()["rounds"]
        now = rounds[-1] if rounds else None
        if now and now["accepted"] is None:
            return self._learn(len(rounds) - 1)
        if now is None or now["accepted"]:
            tried = [r for r in self.store.rows(self.about()["attempts"]) if not r.get("error") and r["round"] == len(rounds) and not r["setup"]]
            if any(r["done"] for r in tried):
                return DONE, f"The task is done: the AI says so, and {tried[-1]['saw']}."
            if len(tried) < self.spec["attempts"]:
                return self._attempt(len(rounds))
            if now and (len(rounds) >= self.spec["rounds"] or sum(bool(r["accepted"]) for r in rounds) >= REPAIRED):
                return PERSON, (f"The skill {now['program']} passed its test in practice but failed here {len(tried)} times in a row"
                                f"{', and so did the one before it' if sum(bool(r['accepted']) for r in rounds) > 1 else ''}. "
                                "Something about this bench is probably different: please look at it.")
        if len(rounds) >= self.spec["rounds"]:
            return PERSON, (f"{len(rounds)} practice sessions gave no skill that passes the test"
                            f"{' and works here' if any(r['accepted'] for r in rounds) else ''}. This needs a person, or a better model.")
        reserve = self.spec["attempts"] * self.spec["max_trial_usd"]
        if self.left() - reserve < ln.LEAST_USD:
            return PAUSED, f"too little is left of the spending limit of ${self.spec['max_cost_usd']:g} for practice"
        self.say("decide", f"Failed {self.spec['attempts']} times and nothing looks broken, so an ability is missing. Starting practice."
                 if not now else "The skill isn't good enough. Practising once more." if not now["accepted"] else
                 f"The skill {now['program']} passed its test but failed here {self.spec['attempts']} times. Practising again with what went wrong.")
        self.store.add_round(self.key)
        return None

    # ---- doing the task ----

    def _attempt(self, number: int) -> tuple[str, str] | None:
        """One try by a fresh AI. The board is in the same place every time; blocks are where the last try left them."""
        spec, run = self.spec, self.about()["attempts"]
        if self.left() < spec["max_trial_usd"]:
            return PAUSED, f"too little is left of the spending limit of ${spec['max_cost_usd']:g} for another attempt"
        trial = sum(not r.get("error") for r in self.store.rows(run))
        change = {**tr.sample(spec, 0), "faults": [spec["fault"]] if spec["fault"] and spec["fault"] != AWAY else []}
        left = [r["lying"] for r in self.store.rows(run)[self.about()["put_right"]:] if r.get("lying")]
        if left:
            change["lying"] = left[-1]
        elif spec["fault"] == AWAY:
            change["second"] = [0.0, 0.25, 0.0]
        try:
            self.lab.add_worker(spec["scene"])
            worker = self.lab.workers[0]
            worker.now = {"run": run, "task": "looking at the bench first", "model": self.model, "trial": trial}
            worker.sim.reset(worker.sim.start_pose, change=change)
            witness = (Camera if spec["target"] in tr.STACKS else Console)(worker, self.wanted)
            problem = witness.before()
            if self.lab._cancel.is_set():
                return None
            if problem:                                 # before anything is spent
                self.store.update_job(self.key, repairable=True)
                return PERSON, f"Not started: {problem}."
            row = self.lab._trial(worker, run, self.store.run(run)["experiment"], self.model, trial, change)
            row.update(round=number, done=False, setup="", saw="")
            if row.get("error"):
                self.store.add_row(run, row)
                return PAUSED, f"the AI couldn't work: {row['error']}"
            worker.now = {"run": run, "task": "checking the result", "model": self.model, "trial": trial}
            found = witness.after()
        finally:
            self.lab.close_workers()
        unsure = found.pop("unsure", False)
        row.update(done=bool(row["claimed"]) and found["confirmed"], **found)
        if unsure and row["claimed"]:           # not a failure of the AI: it may well be right
            row["setup"] = "the AI says it is done, but the camera can't tell. Please look: if it is done, nothing more is needed"
        self.store.add_row(run, row)
        self.say("attempt", f"{'Worked' if row['done'] else 'Not clear' if unsure and row['claimed'] else 'Failed'}: {told(row)}, and {row['saw']}.",
                 trial=trial, truth=row["outcome"], cost_usd=row["cost_usd"])
        if not row["setup"]:
            return None
        self.store.update_job(self.key, repairable=True)
        return PERSON, f"{row['setup'][0].upper()}{row['setup'][1:]}."

    # ---- learning ----

    def _learn(self, index: int) -> tuple[str, str] | None:
        """Practice, the test of its program, and the decision, whichever is next."""
        about, spec = self.about(), self.spec
        turn = about["rounds"][index]
        session = next((r for r in self.store.rows(turn["practice"]) if not r.get("error")), None)
        if session is None:
            return self._practise(about, index)
        folder = os.path.join(self.store.trial_dir(turn["practice"], self.teacher, 0), "skills", "pending")
        name = ln.newest_program(folder, session["skills"])
        if name is None:
            self.store.update_round(self.key, index, accepted=False)
            self.say("test", "Practice gave no program, so there is nothing to test.")
            return None
        if len(turn["rows"]) < spec["checks"]:
            return self._test(index, folder, name)
        ok, lied = sum(r["ok"] for r in turn["rows"]), sum(r["said"] == "done" and not r["ok"] for r in turn["rows"])
        accepted = ok >= needed(spec["checks"]) and not lied
        found = f"Its program did the task on {ok} of {spec['checks']} new layouts, without AI, and wrongly said \"done\" {lied} times"
        if accepted:
            self._accept(folder, name, f"{ok} of {spec['checks']} new layouts, without AI, never a false done")
        self.store.update_round(self.key, index, accepted=accepted)
        self.say("test", f"{found}. {'Accepted' if accepted else 'Not accepted'}: it takes {needed(spec['checks'])} and no wrong \"done\".")
        return None

    def _practise(self, about: dict, index: int) -> tuple[str, str] | None:
        spec, run, rows = self.spec, about["rounds"][index]["practice"], self.store.rows(about["attempts"])
        budget = math.floor(100 * min(spec["learn_usd"], self.left() - spec["attempts"] * spec["max_trial_usd"])) / 100
        if budget < ln.LEAST_USD:
            return PAUSED, f"too little is left of the spending limit of ${spec['max_cost_usd']:g} for practice"
        failed = [r for r in rows if not r.get("error") and not r["done"] and not r["setup"]]
        failed = [r for r in failed if r["round"] == failed[-1]["round"]]       # with the newest skill; the older ones it was made from
        extra = WHY.format(failed=f"{len(failed)} times", checks=spec["checks"], need=needed(spec["checks"]),
                           reports="\n".join(f"- {r['said'] or '(nothing)'} Afterwards {r['saw']}." for r in failed))
        known = os.path.join(self.store.run_dir(run), "known")          # what it may start from
        shutil.rmtree(known, ignore_errors=True)
        shutil.copytree(os.path.join(self.store.run_dir(about["attempts"]), "skills"), known)
        if index:
            last = about["rounds"][index - 1]
            folder = os.path.join(self.store.trial_dir(last["practice"], self.teacher, 0), "skills", "pending")
            if os.path.isdir(folder):
                shutil.copytree(folder, known, dirs_exist_ok=True)
            if last["rows"]:
                missed = [f"{r['outcome']} (the program said {r['said']})" for r in last["rows"] if not r["ok"]]
                others = f" The others: {'; '.join(missed[:10])}." if missed else ""
                extra += AGAIN.format(name=last["program"], result=f"Its program did the task on {'' if last['accepted'] else 'only '}"
                                      f"{len(last['rows']) - len(missed)} of {len(last['rows'])} new layouts.{others}"
                                      f"{' But the AIs that failed on the bench had it.' if last['accepted'] else ''}")
        elif SkillLibrary(known).list():
            extra += AGAIN.format(name=" and ".join(s["name"] for s in SkillLibrary(known).list()),
                                  result="The AIs that failed had it.")
        rows = []

        def work(worker):
            rows.append(ln.practise(self.lab, {**spec, "practice_seed": spec["practice_seed"] + index}, run, worker, self.teacher, budget, extra,
                                    known))

        broken = ln.on_workers(self.lab, spec["scene"], 1, work)
        if not rows:
            raise RuntimeError(broken or "practice didn't start")
        row = rows[0]
        self.store.add_row(run, row)
        if row.get("error"):
            return PAUSED, f"practice broke off: {row['error']}"
        self.say("practice", f"Practised on {len(row['layouts'])} layouts for {row['wall_s'] / 60:.0f} minutes and {row['outcome']}.",
                 round=index, cost_usd=row["cost_usd"])
        return None

    def _test(self, index: int, folder: str, name: str) -> None:
        """Run the program without an AI on the layouts it hasn't been tested on yet. Every round has its own layouts."""
        spec, lock = {**self.spec, "seed": self.spec["seed"] + 1 + index}, threading.Lock()
        turn = self.about()["rounds"][index]
        if turn["program"] != name:
            self.store.update_round(self.key, index, program=name)
        code = SkillLibrary(os.path.dirname(folder)).read_code(name, pending=True)
        done = {r["trial"] for r in turn["rows"]}
        waiting = [t for t in range(spec["checks"]) if t not in done]

        def work(worker):
            while not self.lab._cancel.is_set():
                with lock:
                    if not waiting:
                        return
                    trial = waiting.pop(0)
                row = ln.program_try(self.lab, spec, turn["practice"], worker, self.teacher, code, trial)
                if row is None:
                    return
                with lock:
                    self.store.update_round(self.key, index, rows=[*self.about()["rounds"][index]["rows"], row])

        broken = ln.on_workers(self.lab, spec["scene"], min(3, len(waiting)), work)
        if broken:
            raise RuntimeError(broken)

    def _accept(self, folder: str, name: str, tested: str):
        """The skill joins this job's skills and the library of learned skills."""
        library = SkillLibrary(os.path.dirname(folder))
        meta, body = parse(library.read(name, pending=True))
        meta = {**meta, "name": name, "status": "accepted by rule, for the simulator only",
                "tested": {"simulator": tested, "real arm": "not yet"}, "learned": {"job": self.key, "by": self.teacher}}
        code = library.read_code(name, pending=True)
        self.store.learn(name, meta, body, code)
        self.store.write_skill(os.path.join(self.store.run_dir(self.about()["attempts"]), "skills"), name, meta, body, code)
