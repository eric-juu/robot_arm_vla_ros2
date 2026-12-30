"""
Does something help a model learn? One practice says little: the same model can learn a task in one session and fail in
the next (ASPIRE saw 0, 100 and 0 % for one task). So here one model practises the same task several times, each time from
nothing, and every program it ends up with runs without an AI on the same new layouts.

With both `versions`, half of the sessions differ in one thing only:

    plain    practice as usual: after a try the AI learns what happened in the end
    record   it can also look up every step of its tries (practice_steps, practice_step)

Session n of both versions practises on the same layouts. A session that ends without a program counts as 0; one that broke
off for a reason that isn't the model's (the plan's limit, a lost connection) is kept in the list, doesn't count, and is done
again when the run goes on. A spec is a JSON object:

    {"version": 1, "name": "Two buttons", "task": "two-buttons", "model": "claude-code:claude-opus-5-5",
     "versions": ["plain", "record"], "repeats": 3, "checks": 50, "seed": 301, "practice_seed": 11, "learn_usd": 4,
     "learn_minutes": 60, "max_cost_usd": 24, "at_once": 2}
"""
import os
import statistics
import threading

from k1_agent.lab import trials as tr
from k1_agent.lab.learning import LEAST_USD, TASKS, newest_program, on_workers, practise, program_try

VERSION = 1
VERSIONS = {"plain": "sees the end result", "record": "can look up every step"}
LIMITS = {"repeats": (3, 1, 10), "checks": (50, 1, 200), "practice_seed": (11, 0, 99), "learn_usd": (4.0, LEAST_USD, 100),
          "learn_minutes": (60, 1, 240)}


def check(spec: dict) -> dict:
    """A clean copy of a spec, or ExperimentError."""
    if not isinstance(spec, dict) or spec.get("version", VERSION) != VERSION:
        raise tr.ExperimentError("repeated practice is a JSON object of version 1")
    if spec.get("task") not in TASKS:
        raise tr.ExperimentError(f"the task must be one of {', '.join(TASKS)}")
    spec = {**TASKS[spec["task"]], **{k: v for k, v in spec.items() if v is not None}}
    clean = {"version": VERSION, "task": spec["task"]}
    for name, (default, low, high) in LIMITS.items():
        value, whole = spec.get(name, default), isinstance(default, int)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high or (whole and value != int(value)):
            raise tr.ExperimentError(f"{name} must be a number from {low:g} to {high:g}")
        clean[name] = int(value) if whole else float(value)
    if clean["practice_seed"] + clean["repeats"] > 100:
        raise tr.ExperimentError("every repeat practises on the next seed, and those from 100 up are for the tests")
    versions = spec.get("versions", list(VERSIONS))
    if not isinstance(versions, list) or not versions or len(set(map(str, versions))) != len(versions) or not all(v in VERSIONS for v in map(str, versions)):
        raise tr.ExperimentError(f"versions are {' and '.join(VERSIONS)}, or one of them")
    if spec.get("model") in tr.BASELINES or not isinstance(spec.get("model"), str):
        raise tr.ExperimentError("choose one AI model")
    clean["versions"] = [v for v in VERSIONS if v in versions]
    as_tried = tr.check({"seed": 301, "max_cost_usd": clean["learn_usd"] * len(versions) * clean["repeats"], **{k: v for k, v in spec.items() if k in (
        "name", "scene", "target", "vary", "seed", "prompt", "max_cost_usd", "at_once")}, "version": tr.VERSION, "trials": 1, "models": [spec["model"]]})
    if as_tried["seed"] < 100:
        raise tr.ExperimentError("seeds up to 99 are for practice; take a higher one for the tests")
    return {**clean, "model": spec["model"], **{k: as_tried[k] for k in ("name", "scene", "target", "vary", "seed", "prompt", "max_cost_usd", "at_once")}}


def sessions(spec: dict) -> list[dict]:
    """Every practice session, in the order they start: the versions take turns at going first."""
    out = []
    for repeat in range(spec["repeats"]):
        pair = [{"trial": repeat * len(VERSIONS) + list(VERSIONS).index(v), "repeat": repeat, "version": v} for v in spec["versions"]]
        out += pair[::-1] if repeat % 2 else pair
    return out


def summary(spec: dict, rows: list[dict], tests: dict) -> list[dict]:
    """A line per version. rows: the practice sessions, also those that broke off; tests: trial -> {"program", "rows"}."""
    lines = []
    for version in spec["versions"]:
        found = []
        for session in [s for s in sessions(spec) if s["version"] == version]:
            row = next((r for r in rows if r["trial"] == session["trial"] and not r.get("error")), None)
            test = tests.get(str(session["trial"]), {"program": None, "rows": []})
            ran = test["rows"]
            whole = row is not None and (len(ran) >= spec["checks"] or not row.get("program"))
            found.append({**session, "practice": row, "program": row and row.get("program"), "tests": len(ran), "ok": sum(r["ok"] for r in ran),
                          "false_successes": sum(r["said"] == "done" and not r["ok"] for r in ran),
                          "false_alarms": sum(r["said"] == "not done" and r["ok"] for r in ran),
                          "unsure": sum(r["said"] in ("not sure", "no verdict") for r in ran),
                          "score": (sum(r["ok"] for r in ran) / spec["checks"] if row.get("program") else 0.0) if whole else None})
        found.sort(key=lambda s: s["repeat"])
        scores, costs = [s["score"] for s in found if s["score"] is not None], [s["practice"]["cost_usd"] for s in found
                                                                               if s["practice"] and s["practice"].get("cost_usd") is not None]
        lines.append({"version": version, "sessions": found, "done": len(scores), "mean": statistics.mean(scores) if scores else None,
                      "low": min(scores, default=None), "high": max(scores, default=None), "cost_usd": statistics.mean(costs) if costs else None,
                      "tests": sum(s["tests"] for s in found), "false_successes": sum(s["false_successes"] for s in found)})
    return lines


class Repeats:
    """Carries out (or goes on with) one of these for a Lab."""

    def __init__(self, lab, key: str):
        self.lab, self.store, self.key = lab, lab.store, key
        self.spec = self.store.repeats(key)["spec"]
        self._lock = threading.Lock()

    def about(self) -> dict:
        return self.store.repeats(self.key)

    def rows(self) -> list[dict]:
        return self.store.rows(self.about()["practice"])

    def spent(self) -> float:
        """A session that never told its cost counts with its limit."""
        return sum(r.get("budget") or 0 if r.get("cost_usd") is None else r["cost_usd"] for r in self.rows())

    def run(self) -> dict:
        note = "stopped"
        try:
            note = self._practice()
            note = "; ".join(n for n in (note, "" if self.lab._cancel.is_set() else self._test()) if n)     # what is there is tested anyway
        except Exception as e:
            note = f"broke off: {type(e).__name__}: {e}"[:300]
            raise
        finally:
            stopped = self.lab._cancel.is_set()
            self.store.update_repeats(self.key, note="stopped" if stopped else note, finished=not note and not stopped)
        return {}

    def _practice(self) -> str:
        spec, run = self.spec, self.about()["practice"]
        done = {r["trial"] for r in self.rows() if not r.get("error")}
        waiting, notes, under_way = [s for s in sessions(spec) if s["trial"] not in done], [], 0
        if not waiting:
            return ""

        def work(worker):
            nonlocal under_way
            while not self.lab._cancel.is_set():
                with self._lock:
                    if not waiting or notes:            # after a failure that isn't the model's, the next would fail the same
                        return
                    if self.spent() + (under_way + 1) * spec["learn_usd"] > spec["max_cost_usd"] + 0.005:
                        notes.append(f"paused at the spending limit of ${spec['max_cost_usd']:g}")
                        return
                    session = waiting.pop(0)
                    under_way += 1
                row = practise(self.lab, {**spec, "practice_seed": spec["practice_seed"] + session["repeat"]}, run, worker, spec["model"],
                               spec["learn_usd"], trial=session["trial"], record=session["version"] == "record")
                folder = os.path.join(self.store.trial_dir(run, spec["model"], session["trial"]), "skills", "pending")
                row.update(session, program=newest_program(folder, row["skills"]))
                with self._lock:
                    under_way -= 1
                    self.store.add_row(run, row)
                    if row.get("error") and not self.lab._cancel.is_set():
                        notes.append(row["error"])

        broken = on_workers(self.lab, spec["scene"], min(spec["at_once"], len(waiting)), work)
        return "; ".join([*notes, *([broken] if broken else [])])[:600]

    def _test(self) -> str:
        """Every program on the same layouts, without an AI: layout 1 by all of them, then layout 2."""
        spec, run, jobs = self.spec, self.about()["practice"], []
        for row in self.rows():
            if row.get("error") or not row.get("program"):
                continue
            path = os.path.join(self.store.trial_dir(run, spec["model"], row["trial"]), "skills", "pending", row["program"] + ".py")
            with open(path, encoding="utf-8") as f:
                code = f.read()
            done = {r["trial"] for r in self.about()["tests"].get(str(row["trial"]), {}).get("rows", [])}
            jobs += [(layout, row["trial"], row["program"], code) for layout in range(spec["checks"]) if layout not in done]
        jobs.sort(key=lambda job: job[:2])
        if not jobs:
            return ""

        def work(worker):
            while not self.lab._cancel.is_set():
                with self._lock:
                    if not jobs:
                        return
                    layout, trial, name, code = jobs.pop(0)
                row = program_try(self.lab, spec, run, worker, spec["model"], code, layout)
                if row is None:
                    return
                with self._lock:
                    tests = self.about()["tests"]
                    mine = tests.get(str(trial), {"program": name, "rows": []})
                    self.store.update_repeats(self.key, tests={**tests, str(trial): {**mine, "rows": [*mine["rows"], row]}})

        return on_workers(self.lab, spec["scene"], min(tr.MAX_AT_ONCE, len(jobs)), work)
