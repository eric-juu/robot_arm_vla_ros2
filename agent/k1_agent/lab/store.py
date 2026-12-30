"""
Experiments and runs on disk, in one folder (`experiments_dir`, ~/.k1_agent/experiments):

    experiments/<id>.json       experiments made in the Lab
    runs/<id>/run.json          a run: its experiment, when it started, what stopped it, the code's version
    runs/<id>/rows.jsonl        one line per finished trial, written at once, so nothing is lost if the Lab closes
    runs/<id>/trials/<name>/    what the AI did in one trial: its trace and the pictures it saw
    suites/<id>.json            benchmark suites made in the Lab
    suite-runs/<id>.json        a run of a suite: the suite, and the ids of its runs, one per task
    learning/<id>.json          a learning run (lab.learning): its spec, and the ids of its runs
    repeats/<id>.json           repeated practice (lab.repeats): its spec, the id of its run, and how each program did
    jobs/<id>.json              a job (lab.coordinator): its spec, its log, and the ids of its runs
    learned/<name>.md, .py      skills that jobs learned and accepted, for the simulator only; learned/old/ keeps replaced ones
    bench/<id>/report.json      a self-running test (k1_agent.bench, k1_agent.blocks), and a picture of each step that didn't work

Experiments in agent/experiments and suites in agent/experiments/suites (`shared`) are part of the repository: they show up too, but only git changes them.
"""
import json
import os
import re
import secrets
import shutil
import statistics
import threading
import time

import yaml

from k1_agent.lab.trials import BASELINES, ExperimentError, check, check_suite, likely_range, suite_experiments
from k1_agent.skills import SkillLibrary

SHARED = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "experiments")
PARENTS = ("suite", "learning", "repeats", "job")        # a run that is part of one of these names it
ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def _json(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def compare(experiment: dict, rows: list[dict]) -> list[dict]:
    """One line per model: how often it worked, how long it took and what it cost. Trials that broke off (the plan's
    limit, STOP) say nothing about the model: they only count as cost."""
    lines = []
    for model in experiment["models"]:
        mine = [r for r in rows if r["model"] == model]
        scored = [r for r in mine if not r.get("error")]
        ok = sum(r["ok"] for r in scored)
        low, high = likely_range(ok, len(scored))
        line = {"model": model, "ok": ok, "trials": len(scored), "low": round(low, 3), "high": round(high, 3)}
        if model not in BASELINES:
            costs = [r["cost_usd"] for r in mine if r.get("cost_usd") is not None]
            line.update(
                seconds=statistics.median(r["wall_s"] for r in scored) if scored else None,
                cost_usd=round(sum(costs), 4) if costs else None, unpriced=len(mine) - len(costs),
                cost_per_success=round(sum(costs) / ok, 4) if ok and costs else None,
                wrong_claims=sum(bool(r["claimed"]) != r["ok"] for r in scored),
                false_successes=sum(bool(r["claimed"]) and not r["ok"] for r in scored),
                program_runs=sum(bool(r.get("program_said")) for r in scored),
                program_false_successes=sum(r.get("program_said") == "done" and not r["ok"] for r in scored),
                problem=next((r["error"] for r in reversed(mine) if r.get("error")), "") if len(scored) <
                experiment["trials"] else "")
        lines.append(line)
    return lines


class Store:

    def __init__(self, folder: str, shared: str = SHARED):
        self.folder, self.shared = folder, shared
        self._lock = threading.Lock()
        for kind in ("experiments", "runs", "suites", "suite-runs", "bench", "learning", "repeats", "jobs", "learned"):
            os.makedirs(os.path.join(folder, kind), exist_ok=True)

    @staticmethod
    def _id(key) -> str:
        if not isinstance(key, str) or not ID.match(key):
            raise ExperimentError("no such experiment, suite or run")
        return key

    @staticmethod
    def _write(path: str, data: dict):
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(path + ".tmp", path)

    # ---- experiments and suites ----

    def _shared(self, suite: bool) -> str:
        return os.path.join(self.shared, "suites") if suite else self.shared

    def _own(self, suite: bool, key: str = "") -> str:
        return os.path.join(self.folder, "suites" if suite else "experiments", key and self._id(key) + ".json")

    def experiments(self, suite: bool = False) -> list[dict]:
        found, clean = {}, check_suite if suite else check
        for folder, shared in ((self._shared(suite), True), (self._own(suite), False)):
            for name in os.listdir(folder) if os.path.isdir(folder) else []:
                if name.endswith(".json") and ID.match(name[:-5]):
                    try:
                        found[name[:-5]] = {**clean(_json(os.path.join(folder, name))), "id": name[:-5], "shared": shared}
                    except (ValueError, OSError):       # a damaged file doesn't hide the others
                        continue
        return sorted(found.values(), key=lambda e: (not e["shared"], e["name"].lower()))

    def suites(self) -> list[dict]:
        return self.experiments(suite=True)

    def save(self, spec: dict, key: str | None = None, suite: bool = False) -> str:
        spec = check_suite(spec) if suite else check(spec)
        if key is None or os.path.exists(os.path.join(self._shared(suite), self._id(key) + ".json")):    # a copy of a shared one
            slug = re.sub(r"[^a-z0-9]+", "-", spec["name"].lower()).strip("-")[:40] or "experiment"
            key = f"{slug}-{secrets.token_hex(3)}"
        self._write(self._own(suite, key), spec)
        return key

    def delete(self, key: str, suite: bool = False):
        try:
            os.remove(self._own(suite, self._id(key)))
        except FileNotFoundError:
            pass

    # ---- runs ----

    def run_dir(self, key: str) -> str:
        path = os.path.join(self.folder, "runs", self._id(key))
        if not os.path.isfile(os.path.join(path, "run.json")):
            raise ExperimentError("no such run")
        return path

    def new_run(self, spec: dict, versions: dict, **about) -> str:
        key = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        os.makedirs(os.path.join(self.folder, "runs", key, "trials"))
        self._write(os.path.join(self.folder, "runs", key, "run.json"),
                    {"experiment": check(spec), "started": time.strftime("%Y-%m-%d %H:%M"), "note": "", "versions": versions, **about})
        return key

    def update_run(self, key: str, **changes):
        path = os.path.join(self.run_dir(key), "run.json")
        with self._lock:
            self._write(path, {**_json(path), **changes})

    def add_row(self, key: str, row: dict):
        with self._lock, open(os.path.join(self.run_dir(key), "rows.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def rows(self, key: str) -> list[dict]:
        rows = []
        try:
            with open(os.path.join(self.run_dir(key), "rows.jsonl"), encoding="utf-8") as f:
                for line in f:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:                  # cut off when the computer went down
                        continue
        except FileNotFoundError:
            pass
        return rows

    def run(self, key: str) -> dict:
        about, rows = _json(os.path.join(self.run_dir(key), "run.json")), self.rows(key)
        spec, lines = about["experiment"], compare(about["experiment"], rows)
        done = sum(line["trials"] for line in lines)
        return {**about, "id": key, "rows": rows, "models": lines, "done": done,
                "total": spec["trials"] * len(spec["models"])}

    def runs(self) -> list[dict]:
        """Newest first, without their rows, and without those that belong to a suite, a learning run or a job."""
        found = []
        for key in sorted(os.listdir(os.path.join(self.folder, "runs")), reverse=True):
            try:
                run = self.run(key)
                if any(run.get(k) for k in PARENTS):
                    continue
                found.append({k: run[k] for k in ("id", "started", "note", "done", "total", "models")} |
                             {"name": run["experiment"]["name"]})
            except (ValueError, OSError, KeyError):
                continue
        return found

    def delete_run(self, key: str):
        shutil.rmtree(self.run_dir(key))

    # ---- runs of a suite ----

    def _suite_run(self, key: str) -> str:
        path = os.path.join(self.folder, "suite-runs", self._id(key) + ".json")
        if not os.path.isfile(path):
            raise ExperimentError("no such run of a suite")
        return path

    def new_suite_run(self, suite: dict, versions: dict) -> str:
        suite = check_suite(suite)
        key = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        runs = [self.new_run(spec, versions, suite=key) for spec in suite_experiments(suite)]
        self._write(os.path.join(self.folder, "suite-runs", key + ".json"),
                    {"suite": suite, "started": time.strftime("%Y-%m-%d %H:%M"), "note": "", "runs": runs})
        return key

    def update_suite_run(self, key: str, **changes):
        path = self._suite_run(key)
        with self._lock:
            self._write(path, {**_json(path), **changes})

    def suite_run(self, key: str) -> dict:
        """`tasks` holds each task's comparison, `models` the one over all tasks together."""
        about = _json(self._suite_run(key))
        suite, runs = about["suite"], [self.run(r) for r in about["runs"]]
        everything = {"models": suite["models"], "trials": suite["trials"] * len(runs)}
        return {**about, "id": key, "models": compare(everything, [row for r in runs for row in r["rows"]]),
                "tasks": [{"run": r["id"], "name": t["name"], "level": t["level"], "models": r["models"]}
                          for t, r in zip(suite["tasks"], runs)],
                "done": sum(r["done"] for r in runs), "total": sum(r["total"] for r in runs)}

    def suite_runs(self) -> list[dict]:
        found = []
        for name in sorted(os.listdir(os.path.join(self.folder, "suite-runs")), reverse=True):
            try:
                run = self.suite_run(name.removesuffix(".json"))
                found.append({k: run[k] for k in ("id", "started", "note", "done", "total")} | {"name": run["suite"]["name"]})
            except (ValueError, OSError, KeyError):
                continue
        return found

    def delete_suite_run(self, key: str):
        path = self._suite_run(key)
        for run in _json(path)["runs"]:
            try:
                self.delete_run(run)
            except ExperimentError:                 # already gone
                pass
        os.remove(path)

    # ---- learning runs ----

    def new_learning(self, spec: dict, versions: dict) -> str:
        from k1_agent.lab.learning import check as check_learning, tries_of

        spec = check_learning(spec)
        key = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        first, practice = (self.new_run(tries_of(spec, name, spec["models"], spec["max_cost_usd"]), versions, learning=key)
                           for name in ("first tries", "practice"))
        self.update_run(practice, experiment={**self.run(practice)["experiment"], "trials": 1, "seed": spec["practice_seed"]})
        for run in (first, practice):
            os.makedirs(os.path.join(self.run_dir(run), "skills"))          # empty: nobody helps
        self._write(os.path.join(self.folder, "learning", key + ".json"),
                    {"spec": spec, "started": time.strftime("%Y-%m-%d %H:%M"), "note": "", "finished": False, "versions": versions,
                     "first": first, "practice": practice, "again": {}})
        return key

    def _learning(self, key: str) -> str:
        path = os.path.join(self.folder, "learning", self._id(key) + ".json")
        if not os.path.isfile(path):
            raise ExperimentError("no such learning run")
        return path

    def learning(self, key: str) -> dict:
        return {**_json(self._learning(key)), "id": key}

    def update_learning(self, key: str, **changes):
        path = self._learning(key)
        with self._lock:
            self._write(path, {**_json(path), **changes})

    def learning_result(self, key: str) -> dict:
        """The learning run with a line per model: its first tries, its practice, its tries again and the skills it wrote."""
        about = self.learning(key)
        first = {line["model"]: line for line in self.run(about["first"])["models"]}
        sessions = {r["model"]: r for r in self.rows(about["practice"])}
        lines = []
        for model in about["spec"]["models"]:
            session, run = sessions.get(model), about["again"].get(model)
            skills = []
            for name in (session or {}).get("skills", []):
                skill = {"name": name}
                for part, ext in (("note", ".md"), ("program", ".py")):
                    path = os.path.join(self.trial_dir(about["practice"], model, 0), "skills", "pending", name + ext)
                    if os.path.isfile(path):
                        with open(path, encoding="utf-8") as f:
                            skill[part] = f.read()
                skills.append(skill)
            again = self.run(run)["models"][0] if run else None
            lines.append({"model": model, "first": first[model], "practice": session and {k: v for k, v in session.items() if k != "skills"},
                          "again": again, "again_run": run, "skills": skills, "alone": self._alone(about, model)})
        spent = sum(sum(r.get("cost_usd") or 0 for r in self.rows(run)) for run in (about["first"], about["practice"], *about["again"].values()))
        return {**about, "models": lines, "cost_usd": round(spent, 4)}

    @staticmethod
    def _alone(about: dict, model: str) -> dict | None:
        """How the program that a model wrote did by itself, without an AI."""
        found = about.get("alone", {}).get(model)
        rows = found and found["rows"]
        return {"program": found["program"], "ok": sum(r["ok"] for r in rows), "trials": len(rows),
                "false_successes": sum(r["said"] == "done" and not r["ok"] for r in rows),
                "false_alarms": sum(r["said"] == "not done" and r["ok"] for r in rows),
                "unsure": sum(r["said"] in ("not sure", "no verdict") for r in rows)} if rows else None

    def learnings(self) -> list[dict]:
        found = []
        for name in sorted(os.listdir(os.path.join(self.folder, "learning")), reverse=True):
            try:
                about = self.learning(name.removesuffix(".json"))
                found.append({k: about[k] for k in ("id", "started", "note", "finished")} | {"name": about["spec"]["name"]})
            except (ValueError, OSError, KeyError):
                continue
        return found

    # ---- repeated practice ----

    def new_repeats(self, spec: dict, versions: dict) -> str:
        from k1_agent.lab.learning import tries_of
        from k1_agent.lab.repeats import VERSIONS, check as check_repeats

        spec = check_repeats(spec)
        key = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        run = self.new_run(tries_of({**spec, "tries": len(VERSIONS) * spec["repeats"], "max_trial_usd": spec["learn_usd"]}, "practice",
                                    [spec["model"]], spec["max_cost_usd"]), versions, repeats=key)
        self._write(os.path.join(self.folder, "repeats", key + ".json"),
                    {"spec": spec, "started": time.strftime("%Y-%m-%d %H:%M"), "note": "", "finished": False, "versions": versions,
                     "practice": run, "tests": {}})
        return key

    def _repeats(self, key: str) -> str:
        path = os.path.join(self.folder, "repeats", self._id(key) + ".json")
        if not os.path.isfile(path):
            raise ExperimentError("no such repeated practice")
        return path

    def repeats(self, key: str) -> dict:
        return {**_json(self._repeats(key)), "id": key}

    def update_repeats(self, key: str, **changes):
        path = self._repeats(key)
        with self._lock:
            self._write(path, {**_json(path), **changes})

    def repeats_result(self, key: str) -> dict:
        """With a line per version, and what each session wrote."""
        from k1_agent.lab.repeats import summary

        about = self.repeats(key)
        rows, lines = self.rows(about["practice"]), []
        for line in summary(about["spec"], rows, about["tests"]):
            for session in line["sessions"]:
                library = SkillLibrary(os.path.join(self.trial_dir(about["practice"], about["spec"]["model"], session["trial"]), "skills"))
                session["skills"] = [{"name": n, "note": library.read(n, pending=True), "code": library.read_code(n, pending=True)}
                                     for n in (session["practice"] or {}).get("skills", [])]
            lines.append(line)
        return {**about, "lines": lines, "cost_usd": round(sum(r.get("cost_usd") or 0 for r in rows), 4),
                "broke_off": [{k: r.get(k) for k in ("repeat", "version", "error", "cost_usd")} for r in rows if r.get("error")]}

    def all_repeats(self) -> list[dict]:
        found = []
        for name in sorted(os.listdir(os.path.join(self.folder, "repeats")), reverse=True):
            try:
                about = self.repeats(name.removesuffix(".json"))
                found.append({k: about[k] for k in ("id", "started", "note", "finished")} | {k: about["spec"][k] for k in ("name", "model")})
            except (ValueError, OSError, KeyError):
                continue
        return found

    def delete_repeats(self, key: str):
        try:
            self.delete_run(self.repeats(key)["practice"])
        except ExperimentError:                     # already gone
            pass
        os.remove(self._repeats(key))

    def delete_learning(self, key: str):
        about = self.learning(key)
        for run in (about["first"], about["practice"], *about["again"].values()):
            try:
                self.delete_run(run)
            except ExperimentError:                 # already gone
                pass
        os.remove(self._learning(key))

    # ---- jobs, and the skills they learned ----

    def new_job(self, spec: dict, versions: dict) -> str:
        from k1_agent.lab.coordinator import attempts_of, check as check_job, step_spec

        spec = check_job(spec)
        key = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        run = self.new_run(attempts_of(step_spec(spec, 0)), versions, job=key)
        skills = os.path.join(self.run_dir(run), "skills")
        if spec["start_empty"]:
            os.makedirs(skills)
        else:
            shutil.copytree(self.learned_dir, skills, ignore=shutil.ignore_patterns("old"))
        started_with = [s["name"] for s in SkillLibrary(skills).list()]
        self._write(os.path.join(self.folder, "jobs", key + ".json"),
                    {"spec": spec, "started": time.strftime("%Y-%m-%d %H:%M"), "status": "running", "note": "", "versions": versions,
                     "attempts": run, "rounds": [], "past": [], "begin": None, "log": [], "put_right": 0, "repairable": False, "started_with": started_with})
        return key

    def _job(self, key: str) -> str:
        path = os.path.join(self.folder, "jobs", self._id(key) + ".json")
        if not os.path.isfile(path):
            raise ExperimentError("no such job")
        return path

    def job(self, key: str) -> dict:
        return {**_json(self._job(key)), "id": key}

    def update_job(self, key: str, **changes):
        path = self._job(key)
        with self._lock:
            self._write(path, {**_json(path), **changes})

    def next_step(self, key: str, spec: dict, begin: dict | None, line: dict):
        """A step is done. `spec`: the job as the next step sees it; begin: where the blocks lie now; line: for the log."""
        from k1_agent.lab.coordinator import attempts_of

        about = self.job(key)
        run = self.new_run(attempts_of(spec), about["versions"], job=key)
        shutil.copytree(os.path.join(self.run_dir(about["attempts"]), "skills"), os.path.join(self.run_dir(run), "skills"))
        self.update_job(key, past=[*about.get("past", []), {k: about[k] for k in ("attempts", "rounds")}], attempts=run, rounds=[],
                        begin=begin, put_right=0, log=[*about["log"], line])

    def add_round(self, key: str):
        """A practice session is about to begin."""
        about = self.job(key)
        spec, number, step = about["spec"], len(about["rounds"]), self.run(about["attempts"])["experiment"]
        run = self.new_run({**step, "name": f"{step['name'].removesuffix(': attempts')}: practice {number + 1}", "trials": 1,
                            "models": [spec.get("teacher") or spec["model"]], "seed": spec["practice_seed"] + number}, about["versions"], job=key)
        self.update_job(key, rounds=[*about["rounds"], {"practice": run, "program": None, "rows": [], "accepted": None}])

    def update_round(self, key: str, index: int, **changes):
        rounds = self.job(key)["rounds"]
        rounds[index] = {**rounds[index], **changes}
        self.update_job(key, rounds=rounds)

    def job_result(self, key: str) -> dict:
        """The job with its cost so far, all its tries and the skills it wrote. attempts and rounds are those of the step it is at."""
        about = self.job(key)
        steps = [*about.get("past", []), about]
        attempts, skills = [{**r, "step": i} for i, step in enumerate(steps) for r in self.rows(step["attempts"])], []
        cost = sum(r.get("cost_usd") or 0 for r in attempts)
        for number, turn in ((n, turn) for step in steps for n, turn in enumerate(step["rounds"])):
            for session in self.rows(turn["practice"]):
                cost += session.get("cost_usd") or 0
                library = SkillLibrary(os.path.join(self.trial_dir(turn["practice"], session["model"], 0), "skills"))
                skills += [{"round": number, "name": n, "note": library.read(n, pending=True), "program": library.read_code(n, pending=True),
                            "accepted": bool(turn["accepted"]) and n == turn["program"]} for n in session["skills"]]
        return {**about, "tries": attempts, "skills": skills, "cost_usd": round(cost, 4)}

    def jobs(self) -> list[dict]:
        found = []
        for name in sorted(os.listdir(os.path.join(self.folder, "jobs")), reverse=True):
            try:
                about = self.job(name.removesuffix(".json"))
                found.append({k: about[k] for k in ("id", "started", "status")} | {"name": about["spec"]["name"], "model": about["spec"]["model"],
                                                                                "teacher": about["spec"].get("teacher")})
            except (ValueError, OSError, KeyError):
                continue
        return found

    def delete_job(self, key: str):
        """The job and its runs. What it learned stays in the library."""
        about = self.job(key)
        for run in (r for step in [*about.get("past", []), about] for r in (step["attempts"], *(turn["practice"] for turn in step["rounds"]))):
            try:
                self.delete_run(run)
            except ExperimentError:                 # already gone
                pass
        os.remove(self._job(key))

    @property
    def learned_dir(self) -> str:
        return os.path.join(self.folder, "learned")

    def learned(self) -> list[dict]:
        return [{**s, "note": SkillLibrary(self.learned_dir).read(s["name"])} for s in SkillLibrary(self.learned_dir).list()]

    @staticmethod
    def write_skill(folder: str, name: str, meta: dict, body: str, code: str):
        for ext, text in ((".md", "---\n" + yaml.safe_dump(meta, sort_keys=False) + "---\n\n" + body + "\n"), (".py", code)):
            with open(os.path.join(folder, name + ext), "w", encoding="utf-8") as f:
                f.write(text)

    def learn(self, name: str, meta: dict, body: str, code: str):
        self.forget(name)
        self.write_skill(self.learned_dir, name, meta, body, code)

    def forget(self, name: str):
        """Take a learned skill out of the library. It stays in learned/old/."""
        for ext in (".md", ".py"):
            path = os.path.join(self.learned_dir, self._id(name.replace("_", "-")) and name + ext)
            if os.path.isfile(path):
                old = os.path.join(self.learned_dir, "old")
                os.makedirs(old, exist_ok=True)
                os.replace(path, os.path.join(old, f"{time.strftime('%Y%m%d-%H%M%S')}-{name}{ext}"))

    # ---- self-running tests ----

    def new_bench(self, about: dict) -> str:
        key = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        os.makedirs(os.path.join(self.folder, "bench", key))
        self.save_bench(key, {"started": time.strftime("%Y-%m-%d %H:%M"), "status": "running", "findings": [], "steps": [], **about})
        return key

    def _bench(self, key: str) -> str:
        path = os.path.join(self.folder, "bench", self._id(key))
        if not os.path.isdir(path):
            raise ExperimentError("no such test")
        return path

    def save_bench(self, key: str, report: dict):
        with self._lock:
            self._write(os.path.join(self._bench(key), "report.json"), {k: v for k, v in report.items() if k != "id"})

    def bench(self, key: str) -> dict:
        return {**_json(os.path.join(self._bench(key), "report.json")), "id": key}

    def benches(self) -> list[dict]:
        found = []
        for key in sorted(os.listdir(os.path.join(self.folder, "bench")), reverse=True):
            try:
                found.append(self.bench(key))
            except (ValueError, OSError):
                continue
        return found

    def bench_picture(self, key: str, step: int, jpeg: bytes | None = None) -> str:
        path = os.path.join(self._bench(key), f"{int(step):03d}.jpg")
        if jpeg is not None:
            with open(path, "wb") as f:
                f.write(jpeg)
        elif not os.path.isfile(path):
            raise ExperimentError("no such picture")
        return path

    def delete_bench(self, key: str):
        shutil.rmtree(self._bench(key))

    # ---- what an AI did in a trial ----

    def trial_dir(self, key: str, model: str, trial: int) -> str:
        if not isinstance(trial, int) or not isinstance(model, str):
            raise ExperimentError("no such trial")
        name = f"{trial + 1:03d}-{re.sub(r'[^a-z0-9]+', '-', model.lower()).strip('-')[:60]}"
        return os.path.join(self.run_dir(key), "trials", name)

    def _entries(self, key: str, model: str, trial: int) -> list[tuple[dict, str]]:
        """What the trial's traces hold (the runner's own, and for a coding agent its MCP server's), in order, each with its folder."""
        folder, entries = self.trial_dir(key, model, trial), []
        for where, _, names in os.walk(folder):
            if "trace.jsonl" in names:
                with open(os.path.join(where, "trace.jsonl"), encoding="utf-8") as f:
                    for line in f:
                        try:
                            entries.append((json.loads(line), os.path.relpath(where, folder)))
                        except ValueError:
                            continue
        entries.sort(key=lambda e: e[0].get("t", 0))
        return entries

    def program_said(self, key: str, model: str, trial: int) -> str | None:
        """What the last skill program of a trial said of its own work: done, not done, not sure, or no verdict. None if none ran."""
        said = [e.get("said") for e, _ in self._entries(key, model, trial) if e.get("kind") == "skill_verdict"]
        return said[-1] if said else None

    def steps(self, key: str, model: str, trial: int) -> list[dict]:
        """The trial's story from its traces: {text} the AI's words, {tool, args, result, frame} a tool call with the
        picture that came back."""
        entries = self._entries(key, model, trial)
        recorded = {e["name"] for e, _ in entries if e.get("kind") == "call"} | {"practice_program" for e, _ in entries if e.get("kind") == "practice"}
        steps, start = [], entries[0][0].get("t", 0) if entries else 0
        for e, where in entries:
            step, kind = {"t": round(e.get("t", 0) - start, 1)}, e.get("kind")
            if kind == "llm" and (e.get("text") or "").strip():
                step["text"] = e["text"].strip()[:4000]
            elif kind == "call":
                result = {k: v for k, v in (e.get("result") or {}).items() if k != "image"}
                step.update(tool=e["name"], args=e.get("args") or {}, result=json.dumps(result, default=str)[:600],
                            ok=result.get("ok", True) is not False)
                if e.get("frame"):
                    step["frame"] = f"{where}/{e['frame']}".replace("\\", "/").removeprefix("./")
            elif kind == "practice":
                step.update(tool="practice_program", args={"code": e.get("code")}, ok=all(t.get("task_done") for t in e.get("tries") or []),
                            result=json.dumps(e.get("tries"), default=str)[:3000])
            elif kind == "tool_call" and e.get("name") not in recorded:     # done, note...: no arm, no record of it
                step.update(tool=e["name"], args=e.get("arguments") or {}, ok=True)
            elif kind in ("tool_error", "codex_error"):
                step.update(text=f"error: {e.get('message')}")
            else:
                continue
            steps.append(step)
        return steps

    def frame(self, key: str, model: str, trial: int, name: str) -> str:
        folder = os.path.realpath(self.trial_dir(key, model, trial))
        path = os.path.realpath(os.path.join(folder, name))
        if not path.startswith(folder + os.sep) or not path.endswith(".jpg") or not os.path.isfile(path):
            raise ExperimentError("no such picture")
        return path
