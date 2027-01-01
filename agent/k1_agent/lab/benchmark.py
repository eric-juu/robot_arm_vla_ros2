"""
The benchmark: how well do models work out programs for tasks, what does it cost, and do skills carry over? It follows
ASPIRE (arXiv 2607.00272): a model works on practice layouts, and the one program it ends up with runs without an AI on
layouts nobody has seen. Every combination of

    models        any harness and model, with an effort level (k1_agent.harnesses)
    tasks         of k1_agent.lab.learning.TASKS, in this order
    conditions    which skills the AI starts with, and whether it can look up every step of its tries

is done `repeats` times, since one practice can be good or bad luck. `how` says what the AI does:

    practise      it practises and saves a program
    write         zero-shot: it saves a program without trying anything
    test          no AI at all: each condition is a program that exists already

A condition's skills are given as references (Shelf.choices lists them):

    library:NAME                    an approved skill of agent/skills
    learned:NAME                    one that a job learned
    session:RUN/MODEL/TRIAL/NAME    what one practice wrote
    practised:BENCHMARK/TASK/COND   what the same model wrote in the practice with the same number of that benchmark

With `keep` the AI also keeps what it learned on the tasks before: a skill joins its library when the program does the task on
at least ADMIT of `admit_checks` layouts that count for nothing else, without a false "done". `again` lets it go back at the
end, with all it has learned, to the tasks whose skill didn't make it. A spec is a JSON object:

    {"version": 1, "name": "Learning", "how": "practise", "models": ["claude-code:claude-sonnet-5-6@high"],
     "tasks": ["two-buttons", "stack"], "conditions": [{"name": "from nothing", "skills": [], "keep": false, "record": true}],
     "repeats": 3, "checks": 50, "admit_checks": 10, "again": false, "spread": 1, "reference": true, "seed": 301,
     "practice_seed": 11, "learn_usd": 6, "learn_minutes": 60, "max_cost_usd": 30, "at_once": 2}

On disk: benchmarks/ID/about.json, tests.jsonl (one line per run of a program), skills/ (a copy of what the AIs start with), and
one run per task in runs/ with the practices.
"""
import json
import math
import os
import secrets
import shutil
import statistics
import threading
import time

from k1_agent.harnesses import remarks, split
from k1_agent.lab import trials as tr
from k1_agent.lab.learning import KNOWN, LEAST_USD, TASKS, newest_program, on_workers, practise, program_try, tries_of
from k1_agent.skills import SKILL_NAME_RE, SkillLibrary

VERSION = 1
HOW = {"practise": "practises, then its program is tested", "write": "writes a program without trying it", "test": "programs that exist already"}
NO_AI = "no-ai"                 # the "model" of a program that is only tested
ADMIT = 0.8
ADMIT_FROM = 100_000            # the layouts that decide whether a skill is kept start here, far from those that count
LIMITS = {"repeats": (3, 1, 10), "checks": (50, 1, 200), "admit_checks": (10, 1, 50), "practice_seed": (11, 0, 99), "spread": (1.0, 0, 2),
          "seed": (301, 100, 1_000_000), "learn_usd": (6.0, LEAST_USD, 100), "learn_minutes": (60, 1, 240),
          "max_cost_usd": (30.0, 0.01, 1000), "at_once": (2, 1, tr.MAX_AT_ONCE)}
MOST_CONDITIONS, MOST_SKILLS = 6, 10
FIELDS = ("benchmark", "started", "task", "harness", "model", "effort", "condition", "skills_at_start", "step_record", "practice", "went_back",
          "program", "right", "tests", "score", "wrongly_said_done", "cost_usd", "minutes", "ai_calls", "practice_layouts", "ended", "code")


# ---------------- the rules ----------------

def check(spec: dict) -> dict:
    """A clean copy of a spec, or ExperimentError."""
    if not isinstance(spec, dict) or spec.get("version", VERSION) != VERSION:
        raise tr.ExperimentError("a benchmark is a JSON object of version 1")
    how, tasks, models = spec.get("how", "practise"), spec.get("tasks"), spec.get("models")
    if how not in HOW:
        raise tr.ExperimentError(f"how must be one of {', '.join(HOW)}")
    if not isinstance(tasks, list) or not tasks or len(set(map(str, tasks))) != len(tasks) or not all(t in TASKS for t in map(str, tasks)):
        raise tr.ExperimentError(f"choose one or more different tasks: {', '.join(TASKS)}")
    clean = {"version": VERSION, "how": how, "tasks": list(tasks)}
    for name, (default, low, high) in LIMITS.items():
        value, whole = spec.get(name, default), isinstance(default, int)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high or (whole and value != int(value)):
            raise tr.ExperimentError(f"{name} must be a {'whole ' if whole else ''}number from {low:g} to {high:g}")
        clean[name] = int(value) if whole else float(value)
    clean["conditions"] = _conditions(spec.get("conditions"), how)
    clean["again"] = bool(spec.get("again")) and any(c["keep"] for c in clean["conditions"])
    clean["reference"] = bool(spec.get("reference", True))
    clean["must_write"] = bool(spec.get("must_write")) and how == "practise"      # without it: the instructions used until 2026-12-31
    if how == "test":
        models, clean["repeats"] = [NO_AI], 1
    elif not isinstance(models, list) or not models or any(m in tr.BASELINES for m in map(str, models)):
        raise tr.ExperimentError("choose at least one AI model")
    clean["models"] = list(models)
    rounds = (2 if clean["again"] else 1) * clean["repeats"]
    if rounds * len(clean["conditions"]) > tr.MAX_AI_TRIALS:
        raise tr.ExperimentError(f"at most {tr.MAX_AI_TRIALS} practices per model and task")
    if clean["practice_seed"] + rounds > 100:
        raise tr.ExperimentError("every repeat practises on the next seed, and those from 100 up are for the tests")
    name = spec.get("name") or f"{TASKS[tasks[0]]['name']}{f' and {len(tasks) - 1} more' if len(tasks) > 1 else ''}"
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        raise tr.ExperimentError("the name must have 1 to 80 characters")
    clean["name"] = name.strip()
    if how != "test":
        for task in tasks:                  # the models, among other things
            tries_of(of_task(clean, task), "practice", clean["models"], clean["max_cost_usd"])
    return clean


def _conditions(given, how: str) -> list[dict]:
    given = [{"name": "from nothing"}] if given is None and how != "test" else given
    if not isinstance(given, list) or not 1 <= len(given) <= MOST_CONDITIONS or not all(isinstance(c, dict) for c in given):
        raise tr.ExperimentError(f"give 1 to {MOST_CONDITIONS} conditions" if how != "test" else "choose at least one program to test")
    clean = []
    for c in given:
        name, skills = c.get("name"), c.get("skills") or []
        if not isinstance(name, str) or not name.strip() or len(name) > 60:
            raise tr.ExperimentError("every condition needs a name of up to 60 characters")
        if not isinstance(skills, list) or len(skills) > MOST_SKILLS or not all(isinstance(s, str) for s in skills):
            raise tr.ExperimentError(f"a condition may start with up to {MOST_SKILLS} skills")
        if how == "test" and len(skills) != 1:
            raise tr.ExperimentError("to test programs, every condition is exactly one of them")
        clean.append({"name": name.strip(), "skills": list(dict.fromkeys(skills)), "keep": bool(c.get("keep")) and how == "practise",
                      "record": bool(c.get("record", True)) and how == "practise"})
    if len({c["name"] for c in clean}) != len(clean):
        raise tr.ExperimentError("every condition needs its own name")
    return clean


def of_task(spec: dict, task: str) -> dict:
    """What practise() and program_try() need for one task."""
    base = TASKS[task]
    vary = {k: min(v * spec["spread"], tr.VARY[k]) for k, v in base["vary"].items() if spec["spread"]}
    return {**{k: spec[k] for k in ("checks", "seed", "practice_seed", "learn_usd", "learn_minutes", "max_cost_usd", "at_once")},
            "name": f"{spec['name'][:30]}, {task}", "scene": base["scene"], "target": base["target"], "vary": vary,
            "prompt": tr.standard_prompt(base["scene"], base["target"]), "max_trial_usd": spec["learn_usd"],
            "tries": min(tr.MAX_AI_TRIALS, (2 if spec["again"] else 1) * spec["repeats"] * len(spec["conditions"]))}


def sessions(spec: dict, task: str, again: bool = False) -> list[dict]:
    """The practices of one task, in the order they start. Models and conditions take turns at going first."""
    out, conditions, models = [], range(len(spec["conditions"])), spec["models"]
    for repeat in range(spec["repeats"]):
        turn = [{"task": task, "model": m, "condition": c, "repeat": repeat, "again": again,
                 "trial": (repeat + (spec["repeats"] if again else 0)) * len(conditions) + c}
                for m in models for c in conditions if not again or spec["conditions"][c]["keep"]]
        shift = repeat % len(turn) if turn else 0
        out += turn[shift:] + turn[:shift]
    return out


def identity(row: dict) -> tuple:
    return row["task"], row["model"], row["condition"], row["repeat"], bool(row.get("again"))


def plan(spec: dict, prices) -> dict:
    """What a spec comes to, before anybody pays for it."""
    spec, warnings = check(spec), []
    count = 0 if spec["how"] == "test" else len(sessions(spec, spec["tasks"][0])) * len(spec["tasks"])
    back = len(sessions(spec, spec["tasks"][0], True)) * len(spec["tasks"]) if spec["again"] else 0
    for model in spec["models"] if spec["how"] != "test" else []:
        problem, notes = remarks(model, prices)
        if problem:
            raise tr.ExperimentError(f"{model}: {problem}")
        warnings += notes
    most = (count + back) * spec["learn_usd"]
    if most > spec["max_cost_usd"]:
        warnings.append(f"if every practice used its whole budget, it would pause at the limit of ${spec['max_cost_usd']:g} before the end; you could then go on")
    programs = count if spec["how"] != "test" else len(spec["conditions"]) * len(spec["tasks"])
    return {"spec": spec, "practices": count, "going_back": back, "most_usd": most, "tests": programs * spec["checks"], "warnings": warnings}


# ---------------- results ----------------

def summary(spec: dict, rows: list[dict], tests: list[dict]) -> list[dict]:
    """A line per model and condition, with a cell per task. rows: the practices, also those that broke off; tests: every run
    of a program. A practice without a program counts as 0; one that broke off doesn't count."""
    ran = {}
    for t in tests:
        ran.setdefault((identity(t), t["kind"]), {})[t["layout"]] = t
    kept = {}
    for row in rows:
        if not row.get("error"):
            kept.setdefault(identity(row), row)
    lines = []
    for model in spec["models"]:
        for c, condition in enumerate(spec["conditions"]):
            cells = {}
            for task in spec["tasks"]:
                found = []
                for again in (False, True) if spec["again"] and condition["keep"] else (False,):
                    for repeat in range(spec["repeats"]):
                        who = (task, model, c, repeat, again)
                        row = kept.get(who)
                        if again and row is None:
                            continue
                        mine = list(ran.get((who, "test"), {}).values())
                        whole = row is not None and (not row.get("program") or len(mine) >= spec["checks"])
                        admit = list(ran.get((who, "admit"), {}).values())
                        found.append({"repeat": repeat, "again": again, "practice": row, "program": row and row.get("program"), "tests": len(mine),
                                      "ok": sum(t["ok"] for t in mine), "false_successes": sum(t["said"] == "done" and not t["ok"] for t in mine),
                                      "score": (sum(t["ok"] for t in mine) / spec["checks"] if row.get("program") else 0.0) if whole else None,
                                      "kept": admitted(admit, spec) if admit else None})
                cells[task] = {"sessions": found, **_middle([s for s in found if not s["again"]]),
                               "again": _middle([s for s in found if s["again"]]) if any(s["again"] for s in found) else None}
            full = [cells[t] for t in spec["tasks"] if cells[t]["mean"] is not None]
            complete = len(full) == len(spec["tasks"])
            costs = [x["cost_usd"] for x in full if x["cost_usd"] is not None]
            lines.append({"model": model, "condition": condition["name"], "tasks": cells, "complete": complete,
                          "mean": statistics.mean(x["mean"] for x in full) if full else None,
                          "cost_usd": statistics.mean(costs) if costs and len(costs) == len(full) else None,
                          "tests": sum(x["tests"] for x in cells.values()), "false_successes": sum(x["false_successes"] for x in cells.values())})
    return lines


def _middle(found: list[dict]) -> dict:
    scores = [s["score"] for s in found if s["score"] is not None]
    did = [s["practice"] for s in found if s["practice"]]
    costs = [p["cost_usd"] for p in did if p.get("cost_usd") is not None]
    return {"done": len(scores), "mean": statistics.mean(scores) if scores else None, "low": min(scores, default=None), "high": max(scores, default=None),
            "cost_usd": statistics.mean(costs) if costs and len(costs) == len(did) else None,
            "minutes": statistics.mean(p["wall_s"] for p in did) / 60 if did else None,
            "tests": sum(s["tests"] for s in found), "false_successes": sum(s["false_successes"] for s in found)}


def admitted(rows: list[dict], spec: dict) -> bool | None:
    """Whether a skill is good enough to be kept, or None while its check is still going on."""
    if len(rows) < spec["admit_checks"]:
        return None
    return sum(r["ok"] for r in rows) >= math.ceil(ADMIT * spec["admit_checks"]) and not any(r["said"] == "done" and not r["ok"] for r in rows)


def table(about: dict, lines: list[dict]) -> list[dict]:
    """A line per practice with all that is known of it, for a spreadsheet (FIELDS)."""
    spec, out = about["spec"], []
    for line in lines:
        harness, model, effort = split(line["model"]) if line["model"] != NO_AI else ("no AI", "", "")
        condition = next(c for c in spec["conditions"] if c["name"] == line["condition"])
        for task, cell in line["tasks"].items():
            for s in cell["sessions"]:
                p = s["practice"]
                if p is None:
                    continue
                out.append(dict(zip(FIELDS, (
                    spec["name"], about["started"], task, harness, model, effort or ("" if line["model"] == NO_AI else "default"), line["condition"],
                    " ".join(p.get("known") or condition["skills"]), condition["record"], s["repeat"] + 1, s["again"], s["program"] or "", s["ok"], s["tests"],
                    "" if s["score"] is None else round(s["score"], 4), s["false_successes"], "" if p.get("cost_usd") is None else round(p["cost_usd"], 4),
                    round(p["wall_s"] / 60, 1), p.get("calls") or 0, len(p.get("layouts") or []), p.get("reason") or "", about["versions"].get("commit", "")))))
        for task, cell in (about.get("reference") or {}).items() if line is lines[0] else ():
            out.append({**dict.fromkeys(FIELDS, ""), "benchmark": spec["name"], "started": about["started"], "task": task, "harness": "no AI",
                        "condition": "reference: perfect sight", "right": cell["ok"], "tests": cell["tests"],
                        "score": round(cell["ok"] / cell["tests"], 4) if cell["tests"] else ""})
    return out


# ---------------- storage ----------------

class Shelf:
    """The benchmarks of a Store. Reads the results of its forerunner, "repeated practice" (repeats/ID.json), too."""

    def __init__(self, store):
        self.store, self.folder, self._lock = store, os.path.join(store.folder, "benchmarks"), threading.Lock()
        os.makedirs(self.folder, exist_ok=True)

    def _dir(self, key: str) -> str:
        path = os.path.join(self.folder, self.store._id(key))
        if not os.path.isfile(os.path.join(path, "about.json")):
            raise tr.ExperimentError("no such benchmark")
        return path

    def _old(self, key: str) -> str | None:
        path = os.path.join(self.store.folder, "repeats", self.store._id(key) + ".json")
        return path if os.path.isfile(path) else None

    def new(self, spec: dict, versions: dict, library: str) -> str:
        spec = check(spec)
        key = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        folder = os.path.join(self.folder, key)
        os.makedirs(folder)
        try:
            for c, condition in enumerate(spec["conditions"]):
                for m, model in enumerate(spec["models"]):
                    for repeat in range(spec["repeats"]):
                        self._gather(condition["skills"], model, repeat, library, os.path.join(folder, "skills", f"{c}-{m}-{repeat}"), spec["how"] == "test")
            runs = {} if spec["how"] == "test" else {
                task: self.store.new_run(tries_of(of_task(spec, task), "practice", spec["models"], spec["max_cost_usd"]), versions, benchmark=key)
                for task in spec["tasks"]}
        except BaseException:
            shutil.rmtree(folder)
            raise
        self.store._write(os.path.join(folder, "about.json"), {"spec": spec, "started": time.strftime("%Y-%m-%d %H:%M"), "note": "", "finished": False,
                                                               "versions": versions, "runs": runs, "reference": {}})
        return key

    def _gather(self, refs: list[str], model: str, repeat: int, library: str, target: str, programs: bool):
        os.makedirs(target)
        for ref in refs:
            folder, name = self._find(ref, model, repeat, library)
            note, code = os.path.join(folder, name + ".md"), os.path.join(folder, name + ".py")
            if not SKILL_NAME_RE.match(name) or not os.path.isfile(note):
                raise tr.ExperimentError(f"the skill {ref} isn't there any more")
            if programs and not os.path.isfile(code):
                raise tr.ExperimentError(f"{name} is only a note: it has no program to test")
            free, n = name, 2
            while os.path.exists(os.path.join(target, free + ".md")):           # two tasks' skills of the same name
                free, n = f"{name[:44]}-{n}", n + 1
            for path, ext in ((note, ".md"), (code, ".py")):
                if os.path.isfile(path):
                    shutil.copy(path, os.path.join(target, free + ext))

    def _find(self, ref: str, model: str, repeat: int, library: str) -> tuple[str, str]:
        """(folder, name) of a skill."""
        kind, _, rest = ref.partition(":")
        if kind == "library":
            return library, rest
        if kind == "learned":
            return os.path.join(self.store.folder, "learned"), rest
        parts = rest.split("/")
        try:
            if kind == "session":                       # a model's name may have slashes in it
                run, whose, trial, name = parts[0], "/".join(parts[1:-2]), int(parts[-2]), parts[-1]
                return os.path.join(self.store.trial_dir(run, whose, trial), "skills", "pending"), name
            if kind == "practised":
                source, task, condition = parts[0], parts[1], int(parts[2])
                about = self.about(source)
                same = [r for r in self.rows(about) if r["task"] == task and r["condition"] == condition and r["model"] == model
                        and not r.get("error") and not r.get("again")]
                turn = [r for r in same if r["repeat"] == repeat % about["spec"]["repeats"]]
                if not turn or not turn[0].get("program"):
                    raise tr.ExperimentError(f"{model} has no program for {TASKS[task]['name']!r} from practice {repeat % about['spec']['repeats'] + 1} "
                                             f"of {about['spec']['name']!r}; choose single skills instead")
                return os.path.join(self.store.trial_dir(about["runs"][task], model, turn[0]["trial"]), "skills", "pending"), turn[0]["program"]
        except (ValueError, IndexError, KeyError):
            pass
        raise tr.ExperimentError(f"{ref!r} isn't a skill")

    def start_skills(self, key: str, row: dict, spec: dict) -> str:
        return os.path.join(self._dir(key), "skills", f"{row['condition']}-{spec['models'].index(row['model'])}-{row['repeat']}")

    def about(self, key: str) -> dict:
        old = None if os.path.isdir(os.path.join(self.folder, self.store._id(key))) else self._old(key)
        with open(old or os.path.join(self._dir(key), "about.json"), encoding="utf-8") as f:
            about = json.load(f)
        if not old:
            return {**about, "id": key, "old": False}
        was = about["spec"]
        spec = {**{k: was[k] for k in LIMITS if k in was}, "version": VERSION, "how": "practise", "name": was["name"], "models": [was["model"]], "tasks": [was["task"]],
                "conditions": [{"name": {"plain": "sees only the end result", "record": "can look up every step"}[v], "skills": [], "keep": False,
                                "record": v == "record"} for v in was["versions"]], "again": False, "reference": False, "admit_checks": 10, "spread": 1.0}
        return {"spec": spec, "id": key, "old": True, "runs": {was["task"]: about["practice"]}, "reference": {}, "was": was["versions"], "old_tests": about["tests"],
                **{k: about[k] for k in ("started", "note", "finished", "versions")}}

    def update(self, key: str, **changes):
        path = os.path.join(self._dir(key), "about.json")
        with self._lock, open(path, encoding="utf-8") as f:
            self.store._write(path, {**json.load(f), **changes})

    def rows(self, about: dict) -> list[dict]:
        """The practices so far, also those that broke off."""
        spec = about["spec"]
        if spec["how"] == "test":
            return [{"task": task, "model": NO_AI, "condition": c, "repeat": 0, "again": False, "trial": c, "wall_s": 0.0, "cost_usd": 0.0, "outcome": "given",
                     "program": self._given(about["id"], c), "skills": [], "layouts": []} for task in spec["tasks"] for c in range(len(spec["conditions"]))]
        rows = [{**row, "task": task} for task, run in about["runs"].items() for row in self.store.rows(run)]
        return [{**r, "condition": about["was"].index(r["version"]), "again": False} for r in rows] if about["old"] else rows

    def _given(self, key: str, condition: int) -> str:
        return SkillLibrary(os.path.join(self._dir(key), "skills", f"{condition}-0-0")).list()[0]["name"]

    def tests(self, about: dict) -> list[dict]:
        if about["old"]:
            of = {r["trial"]: r for r in self.rows(about) if not r.get("error")}
            return [{**{k: of[int(trial)][k] for k in ("task", "model", "condition", "repeat", "again")}, "kind": "test", **row, "layout": row["trial"]}
                    for trial, x in about["old_tests"].items() if int(trial) in of for row in x["rows"]]
        found = []
        try:
            with open(os.path.join(self._dir(about["id"]), "tests.jsonl"), encoding="utf-8") as f:
                for line in f:
                    try:
                        found.append(json.loads(line))
                    except ValueError:                  # cut off when the computer went down
                        continue
        except FileNotFoundError:
            pass
        return found

    def add_test(self, key: str, row: dict):
        with self._lock, open(os.path.join(self._dir(key), "tests.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def program(self, about: dict, row: dict) -> str:
        """Where the program of a practice is."""
        if about["spec"]["how"] == "test":
            return os.path.join(self._dir(about["id"]), "skills", f"{row['condition']}-0-0", row["program"] + ".py")
        return os.path.join(self.store.trial_dir(about["runs"][row["task"]], row["model"], row["trial"]), "skills", "pending", row["program"] + ".py")

    def result(self, key: str, skills: bool = True) -> dict:
        about = self.about(key)
        rows = self.rows(about)
        lines = summary(about["spec"], rows, self.tests(about))
        for line in lines if skills else ():
            for task, cell in line["tasks"].items():
                for s in cell["sessions"]:
                    p = s["practice"]
                    if p is None:
                        continue
                    folder = os.path.dirname(self.program(about, {**p, "program": p.get("program") or "none"}))
                    names = [p["program"]] if about["spec"]["how"] == "test" else p.get("skills", [])
                    found = SkillLibrary(folder)
                    s["skills"] = [{"name": n, "note": found.read(n), "code": found.read_code(n)} for n in names]
        return {**{k: v for k, v in about.items() if k not in ("old_tests", "was")}, "lines": lines, "cost_usd": round(sum(r.get("cost_usd") or 0 for r in rows), 4),
                "broke_off": [{k: r.get(k) for k in ("task", "model", "condition", "repeat", "error", "cost_usd")} for r in rows if r.get("error")]}

    def table(self, keys: list[str]) -> list[dict]:
        out = []
        for key in keys:
            about = self.about(key)
            out += table(about, summary(about["spec"], self.rows(about), self.tests(about)))
        return out

    def keys(self) -> list[str]:
        old = [n.removesuffix(".json") for n in os.listdir(os.path.join(self.store.folder, "repeats")) if n.endswith(".json")]
        return sorted([*os.listdir(self.folder), *old], reverse=True)

    def all(self) -> list[dict]:
        found = []
        for key in self.keys():
            try:
                about = self.about(key)
                found.append({k: about[k] for k in ("id", "started", "note", "finished", "old")} | {k: about["spec"][k] for k in ("name", "how", "models", "tasks")})
            except (tr.ExperimentError, ValueError, OSError, KeyError):
                continue
        return found

    def choices(self, library: str) -> list[dict]:
        """Every skill a condition can start with: {ref, name, from, code}."""
        found = [{"ref": f"{kind}:{s['name']}", "name": s["name"], "from": words, "code": bool(s.get("code"))}
                 for kind, folder, words in (("library", library, "the skill library"), ("learned", os.path.join(self.store.folder, "learned"), "learned by a job"))
                 for s in SkillLibrary(folder).list()]
        for b in self.all():
            if b["how"] != "practise":
                continue
            about = self.about(b["id"])
            rows = [r for r in self.rows(about) if not r.get("error") and r.get("program")]
            for task in b["tasks"]:
                for c, condition in enumerate(about["spec"]["conditions"]):
                    if any(r["task"] == task and r["condition"] == c for r in rows):
                        found.append({"ref": f"practised:{b['id']}/{task}/{c}", "name": f"{TASKS[task]['name']}: what the same model wrote",
                                      "from": f"{b['name']}, {condition['name']}", "code": False})
            found += [{"ref": f"session:{about['runs'][r['task']]}/{r['model']}/{r['trial']}/{r['program']}", "name": r["program"], "code": True,
                       "from": f"{b['name']}, {split(r['model'])[1]}, {about['spec']['conditions'][r['condition']]['name']}, practice {r['repeat'] + 1}"} for r in rows]
        for learning in self.store.learnings():
            about = self.store.learning(learning["id"])
            for r in self.store.rows(about["practice"]):
                folder = os.path.join(self.store.trial_dir(about["practice"], r["model"], r["trial"]), "skills")
                for s in [] if r.get("error") else SkillLibrary(folder).pending():
                    if s.get("code"):
                        found.append({"ref": f"session:{about['practice']}/{r['model']}/{r['trial']}/{s['name']}", "name": s["name"], "code": True,
                                      "from": f"{learning['name']}, {learning['started']}, {split(r['model'])[1]}"})
        return found

    def delete(self, key: str):
        about = self.about(key)
        for run in about["runs"].values():
            try:
                self.store.delete_run(run)
            except tr.ExperimentError:                  # already gone
                pass
        if about["old"]:
            os.remove(self._old(key))
        else:
            shutil.rmtree(self._dir(key))


# ---------------- carrying one out ----------------

class Benchmark:
    """Carries out (or goes on with) one of these for a Lab."""

    def __init__(self, lab, key: str):
        self.lab, self.shelf, self.key = lab, lab.store.benchmarks, key
        self.about = self.shelf.about(key)
        if self.about["old"]:
            raise tr.ExperimentError("this one was made by an earlier version and can only be looked at")
        self.spec = self.about["spec"]
        self._lock = threading.Lock()

    def run(self) -> dict:
        note, stopped = "", False
        try:
            note = self._all()
        except Exception as e:
            note = f"broke off: {type(e).__name__}: {e}"[:300]
            raise
        finally:
            stopped = self.lab._cancel.is_set()
            self.shelf.update(self.key, note="stopped" if stopped else note, finished=not note and not stopped)
        return {}

    def _all(self) -> str:
        for again in (False, True) if self.spec["again"] else (False,):
            for task in self.spec["tasks"]:
                note = self._practice(task, again) if self.spec["how"] != "test" else ""
                for kind in ("admit", "test"):                      # what is there is tested anyway
                    note = "; ".join(n for n in (note, "" if self.lab._cancel.is_set() else self._test(task, again, kind)) if n)
                if note or self.lab._cancel.is_set():
                    return note
        return self._reference() if self.spec["reference"] else ""

    def spent(self) -> float:
        """A practice that never told its cost counts with its limit."""
        return sum(r.get("budget") or 0 if r.get("cost_usd") is None else r["cost_usd"] for r in self.shelf.rows(self.about))

    def _kept(self, row: dict, rows: list[dict], tests: list[dict]) -> list[dict]:
        """The practices whose skill this one may keep: on other tasks, by the same model, in the same condition and repeat."""
        good = []
        for r in rows:
            if (r["model"], r["condition"], r["repeat"]) == (row["model"], row["condition"], row["repeat"]) and r["task"] != row["task"] and r.get("program") and not r.get("error"):
                if admitted([t for t in tests if t["kind"] == "admit" and identity(t) == identity(r)], self.spec):
                    good.append(r)
        return good

    def _library(self, session: dict, target: str) -> list[str]:
        """Put the skills a session starts with into `target`; returns their names."""
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(self.shelf.start_skills(self.key, session, self.spec), target)
        if self.spec["conditions"][session["condition"]]["keep"]:
            for r in self._kept(session, self.shelf.rows(self.about), self.shelf.tests(self.about)):
                source, name = self.shelf.program(self.about, r).removesuffix(".py"), f"{r['task']}-{r['program']}"[:48].strip("-")
                for ext in (".md", ".py"):
                    if os.path.isfile(source + ext):
                        shutil.copy(source + ext, os.path.join(target, name + ext))
        return [s["name"] for s in SkillLibrary(target).list()]

    def _practice(self, task: str, again: bool) -> str:
        spec, run = of_task(self.spec, task), self.about["runs"][task]
        rows = self.shelf.rows(self.about)
        done, notes, under_way = {identity(r) for r in rows if not r.get("error")}, [], 0
        waiting = [s for s in sessions(self.spec, task, again) if identity(s) not in done]
        if again:                   # only where the first skill wasn't good enough
            tests = self.shelf.tests(self.about)
            waiting = [s for s in waiting if not admitted([t for t in tests if t["kind"] == "admit" and identity(t) == identity({**s, "again": False})], self.spec)]
        if not waiting:
            return ""

        def work(worker):
            nonlocal under_way
            while not self.lab._cancel.is_set():
                with self._lock:
                    if not waiting or notes:            # after a failure that isn't the model's, the next would fail the same
                        return
                    too_much = self.spent() + (under_way + 1) * spec["learn_usd"] > spec["max_cost_usd"] + 0.005
                    if too_much and under_way:
                        pass            # those under way may cost less than their limit: look again when one is done
                    elif too_much:
                        notes.append(f"paused at the spending limit of ${spec['max_cost_usd']:g}")
                        return
                    else:
                        session = waiting.pop(0)
                        under_way += 1
                        folder = os.path.join(self.shelf._dir(self.key), "skills", "now-" + "-".join(str(session[k]) for k in ("condition", "repeat", "trial")) + f"-{self.spec['models'].index(session['model'])}")
                        known = self._library(session, folder)
                if too_much:
                    time.sleep(0.5)
                    continue
                condition, seed = self.spec["conditions"][session["condition"]], spec["practice_seed"] + session["repeat"] + (self.spec["repeats"] if again else 0)
                row = practise(self.lab, {**spec, "practice_seed": seed}, run, worker, session["model"], spec["learn_usd"], extra=KNOWN.format(names=", ".join(known)) if known else "",
                               known=folder, trial=session["trial"], record=condition["record"], write=self.spec["how"] == "write",
                               must_write=bool(self.spec.get("must_write")))
                shutil.rmtree(folder, ignore_errors=True)
                pending = os.path.join(self.lab.store.trial_dir(run, session["model"], session["trial"]), "skills", "pending")
                row.update(session, program=newest_program(pending, row["skills"]), known=known)
                with self._lock:
                    under_way -= 1
                    self.lab.store.add_row(run, row)
                    if row.get("error") and not self.lab._cancel.is_set():
                        notes.append(row["error"])

        broken = on_workers(self.lab, spec["scene"], min(spec["at_once"], len(waiting)), work)
        return "; ".join([*notes, *([broken] if broken else [])])[:600]

    def _test(self, task: str, again: bool, kind: str) -> str:
        """Every program of a task on the same layouts, without an AI: layout 1 by all of them, then layout 2. "admit": the few that decide
        whether a skill is kept."""
        spec, done, jobs = of_task(self.spec, task), {(identity(t), t["layout"]) for t in self.shelf.tests(self.about) if t["kind"] == kind}, []
        first, count = (ADMIT_FROM, self.spec["admit_checks"]) if kind == "admit" else (0, spec["checks"])
        for row in self.shelf.rows(self.about):
            if row["task"] != task or bool(row.get("again")) != again or row.get("error") or not row.get("program") or \
                    kind == "admit" and not self.spec["conditions"][row["condition"]]["keep"]:
                continue
            with open(self.shelf.program(self.about, row), encoding="utf-8") as f:
                code = f.read()
            jobs += [(layout, row, code) for layout in range(first, first + count) if (identity(row), layout) not in done]
        jobs.sort(key=lambda job: (job[0], identity(job[1])))
        if not jobs:
            return ""

        def work(worker):
            while not self.lab._cancel.is_set():
                with self._lock:
                    if not jobs:
                        return
                    layout, row, code = jobs.pop(0)
                found = program_try(self.lab, spec, self.key, worker, row["model"], code, layout)
                if found is None:
                    return
                found.pop("trial")
                self.shelf.add_test(self.key, {**{k: row[k] for k in ("task", "model", "condition", "repeat")}, "again": again, "kind": kind, "layout": layout, **found})

        return on_workers(self.lab, spec["scene"], min(tr.MAX_AT_ONCE, len(jobs)), work)

    def _reference(self) -> str:
        """A fixed program that knows where everything is, on the same layouts: shows that they can be done. In the simulator's fast mode."""
        for task in self.spec["tasks"]:
            if self.shelf.about(self.key)["reference"].get(task):
                continue
            spec = of_task(self.spec, task)
            rows = tr.run_practice({**spec, "trials": spec["checks"]}, "exact", cancelled=self.lab._cancel.is_set)
            if self.lab._cancel.is_set():
                return ""
            self.shelf.update(self.key, reference={**self.shelf.about(self.key)["reference"], task: {"ok": sum(r["ok"] for r in rows), "tests": len(rows)}})
        return ""
