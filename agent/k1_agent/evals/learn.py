"""
Can an agent write the program itself? ASPIRE's loop, on one suite of tasks:

    write a program -> run it on every debug case -> read what failed -> repair -> ... -> freeze -> held-out cases

    k1-agent eval learn evals/diagnosis-tasks.yaml --model claude-code:claude-opus-5-5 --max-cost-usd 5

One program must handle every task: the tasks share a prompt and the fault is hidden, so a program per task would
already know the answer. The rules are fixed before a run:

- A round is one model call. It sees the job, the API, its latest program, that program's score per task, and for
  each failing task one failed case: the checker's messages, what the program returned and printed, and its primitive
  calls. It never sees a scene's parameters, a reference program or a camera image.
- Debug cases are labelled with their task. A program gets no label, so this is what a person debugging it would know.
- The rounds stop when every debug case passes, at `rounds`, or when the next call could pass the spending cap.
- The frozen program is the one with the most debug passes, the earliest if tied. Nothing else decides it.
- It then runs once on the held-out cases (each task's `heldout` shifts, a different seed), with no model.

Everything is kept in the output folder: each round's prompt, reply, program and trials, and learn.json.
"""
import json
import os
import shutil
import subprocess
import tempfile

from k1_agent.evals import evaluate as ev
from k1_agent import vision
from k1_agent.evals import taskgen
from k1_agent.claude_code import find_claude
from k1_agent.primitives import Primitives
from k1_agent.prompts import api_doc
from k1_agent.runner import extract_code
from k1_agent.sandbox import check_program
from k1_agent.tools import ArmToolbox
from k1_agent.trace import Trace

PROGRAM_TIMEOUT = 60        # seconds; a program that never returns costs this much per case
HELD_OUT_SEED_OFFSET = 1000
MAX_LINE = 400              # characters of one traced call in the feedback
MAX_CALLS = 30              # traced calls shown per failed case
MAX_PRINTED = 30            # printed lines shown per failed case

SYSTEM = "You write Python programs that run unattended on a robot bench. You have no tools: reply with text only."

BRIEF = """You are writing one Python program that will run unattended on a robot bench, with no model watching it.

THE JOB (the same words for every case)
{job}

HOW IT IS JUDGED
The same program runs on many cases. Every case starts the same way, but each has its own hidden fault or none, and
its own amounts. The program is not told which. You practise on debug cases for up to {rounds} rounds, and the best
program is then frozen and run on new cases with amounts you have not seen, so measure what you need when the program
runs instead of hard-coding what you see in practice.

THE PROGRAM
Define `run(k1)`. It may use `import math` and the k1 functions below, and no other imports, no files, and no names
starting with an underscore. It gets at most {steps} motion calls and {timeout} seconds per case. Every k1 call returns
a dict with "ok"; a failure has "error" and "message". gray_region's pixels are for the program to compare.
{api}
find_color's colours: {colors}.
Neither you nor the program can view camera images: measure them with find_color, gray_region and color_region. What the program
prints comes back to you for failed cases, so print the measurements you want to see.

`run` must return {{"success": bool, "summary": str}}. success means the job is finished. The summary must end with the
line the job asks for.

Reply with a short diagnosis, then the whole program in one ```python block."""


class LearnError(Exception):
    pass


# ---------------- the model that writes the program ----------------

class ClaudeCodeAuthor:
    """One `claude -p` call per round, with no tools, in an empty folder: it can read nothing but the prompt, and
    this repo's instructions and memory don't load."""

    def __init__(self, model: str, effort: str | None = None, command="claude", use_api_key: bool = False,
                 timeout: float = 900.0):
        self.model, self.effort, self.command = model, effort, command
        self.use_api_key, self.timeout = use_api_key, timeout

    def command_line(self) -> list[str]:
        launcher = list(self.command) if isinstance(self.command, (list, tuple)) else [find_claude(self.command)]
        cmd = launcher + ["-p", "--output-format", "json", "--tools", "", "--strict-mcp-config",
                          "--permission-mode", "dontAsk", "--system-prompt", SYSTEM, "--no-session-persistence"]
        if self.model != "default":
            cmd += ["--model", self.model]
        return cmd + (["--effort", self.effort] if self.effort else [])

    def write(self, prompt: str) -> tuple[str, float | None]:
        env = dict(os.environ)
        if not self.use_api_key:
            env.pop("ANTHROPIC_API_KEY", None)      # bill the signed-in account, as the eval's trials do
        with tempfile.TemporaryDirectory(prefix="k1-learn-") as empty:
            try:      # on stdin: a prompt with feedback is longer than a Windows command line
                out = subprocess.run(self.command_line(), input=prompt, capture_output=True, text=True, encoding="utf-8",
                                     errors="replace", env=env, cwd=empty, timeout=self.timeout)
            except subprocess.TimeoutExpired as e:
                raise LearnError(f"no reply after {self.timeout:.0f} s, and the call's cost is unknown") from e
        try:
            result = json.loads(out.stdout)
        except ValueError as e:
            raise LearnError(f"Claude Code failed: {(out.stderr or out.stdout).strip()[-500:]}") from e
        if result.get("is_error"):
            raise LearnError(f"Claude Code failed: {str(result.get('result'))[:500]}")
        return result.get("result") or "", result.get("total_cost_usd")


class ApiAuthor:
    def __init__(self, spec: ev.ModelSpec, pricing):
        self.provider, self.pricing = ev.make_api_provider(spec), pricing

    def write(self, prompt: str) -> tuple[str, float | None]:
        from k1_agent.providers.base import text_part

        reply = self.provider.chat(SYSTEM, [{"role": "user", "content": [text_part(prompt)]}], [], max_tokens=16000)
        return reply.text, self.pricing.cost(reply.model or self.provider.model, reply.usage)


def make_author(spec: ev.ModelSpec, config: dict):
    from k1_agent.pricing import Pricing

    if spec.provider == "claude-code":
        cc = config.get("claude_code") or {}
        return ClaudeCodeAuthor(spec.model, spec.effort, cc.get("command") or "claude", bool(cc.get("use_api_key")),
                                cc.get("timeout", 900))
    if spec.provider in ("anthropic", "openai", "gemini"):
        pricing = Pricing.load(config.get("pricing_file"))
        if pricing.row(spec.model) is None:
            raise ev.EvalError(f"{spec.model} has no price in pricing.yaml, so the spending cap can't count it")
        return ApiAuthor(spec, pricing)
    raise ev.EvalError(f"eval learn doesn't support {spec.provider} models yet")


# ---------------- what the model is told ----------------

def brief(tasks: list[dict], rounds: int) -> str:
    box = ArmToolbox(Primitives(None), None)
    instance = taskgen.instance(tasks[0], 1)
    return BRIEF.format(job=instance["prompt"], rounds=rounds, steps=(instance.get("budget") or {}).get("max_steps", 60),
                        timeout=PROGRAM_TIMEOUT, api=api_doc(box), colors=", ".join(sorted(vision.COLORS)))


def failed_case(row: dict, run_dir: str) -> str:
    """One failed case, from the checker's messages and the program's own trace. A row's params and sim fields hold
    the scene's hidden state, so only the fields named here may be used."""
    with open(os.path.join(run_dir, row["trace_dir"], "trace.jsonl"), encoding="utf-8") as f:
        entries = [json.loads(line) for line in f]
    ran = next((e for e in entries if e["kind"] == "program_result"), {})
    calls = Trace.summarize([e for e in entries if e["kind"] == "call"], limit=MAX_CALLS).splitlines()
    printed = (ran.get("output") or [])[-MAX_PRINTED:]
    return "\n".join([
        f"### {row['suite_task']}, a failed case",
        f"what was wrong: {'; '.join(row['failures'])}",
        f"the program's error: {ran['error']}" if ran.get("error") else
        f"the program returned: {json.dumps(ran.get('returned'), default=str)[:MAX_LINE]}",
        "printed:\n" + "\n".join(line[:MAX_LINE] for line in printed) if printed else "printed: nothing",
        "calls:\n" + "\n".join(line[:MAX_LINE] for line in calls),
    ])


def score_table(history: list[dict]) -> str:
    tasks = sorted({t for r in history for t in r["by_task"]})
    lines = ["| round | total | " + " | ".join(t.split("-")[0] for t in tasks) + " |",
             "|---|---|" + "---|" * len(tasks)]
    for r in history:
        cells = [f"{r['by_task'][t][0]}/{r['by_task'][t][1]}" if t in r["by_task"] else "-" for t in tasks]
        lines.append(f"| {r['round']} | {r['passed']}/{r['total']} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def round_prompt(start: str, history: list[dict], program: str | None, feedback: str) -> str:
    if not history:
        return f"{start}\n\nThis is round 1. You have no results yet."
    last = history[-1]
    return "\n\n".join([start, f"This is round {last['round'] + 1}. Scores so far:\n{score_table(history)}",
                        f"Your latest program:\n```python\n{program or '(no program)'}\n```",
                        f"How it did:\n{feedback}", "Diagnose what went wrong, then write the whole repaired program."])


# ---------------- running ----------------

def rows_of(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [r for r in map(json.loads, f) if r.get("kind") == "trial"]


def run_program_on(config, tasks, name, programs_dir, out, trials, parallel, seed) -> list[dict]:
    path = ev.run_suite(config, tasks, [ev.ModelSpec("program", name)], out, trials=trials, parallel=parallel,
                        skills_on=False, seed=seed, log=lambda *_: None, programs_dir=programs_dir)
    return rows_of(path)


def tally(rows: list[dict]) -> dict:
    by_task = {}
    for row in rows:
        passed, total = by_task.get(row["suite_task"], (0, 0))
        by_task[row["suite_task"]] = (passed + bool(row["success"]), total + 1)
    return {"passed": sum(p for p, _ in by_task.values()), "total": len(rows), "by_task": by_task}


def held_out_tasks(tasks: list[dict]) -> list[dict]:
    out = []
    for task in tasks:
        task = dict(task)
        task["params"] = {**(task.get("params") or {}), **(task.pop("heldout", None) or {})}
        out.append(task)
    return out


def learn(config: dict, tasks: list[dict], author, out_dir: str, rounds: int = 5, debug_trials: int = 6,
          held_out_trials: int = 20, parallel: int = 4, seed: int = 0, max_cost_usd: float = 5.0, label: str = "",
          log=print) -> dict:
    """Runs the loop and the held-out test. Returns what it also saves as learn.json."""
    out_dir = os.path.abspath(out_dir)
    record_path = os.path.join(out_dir, "learn.json")
    if os.path.exists(record_path):
        raise ev.EvalError(f"{out_dir} already has a run; held-out cases are only run once per program")
    os.makedirs(out_dir, exist_ok=True)
    config = dict(config, program_timeout=PROGRAM_TIMEOUT)
    record = {"model": label, "rounds_allowed": rounds, "debug_trials": debug_trials, "held_out_trials": held_out_trials,
              "seed": seed, "max_cost_usd": max_cost_usd, "tasks": [t["id"] for t in tasks], "rounds": [],
              "cost_usd": 0.0, "stopped": None, "frozen_round": None, "held_out": None}

    def save():
        with open(record_path, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=1)

    start = brief(tasks, rounds)
    program, feedback, dearest = None, "", 0.0
    for number in range(1, rounds + 1):
        if record["cost_usd"] + dearest > max_cost_usd:
            record["stopped"] = f"the next round could pass the ${max_cost_usd:.2f} cap"
            break
        folder = os.path.join(out_dir, f"round-{number}")
        os.makedirs(folder)
        prompt = round_prompt(start, record["rounds"], program, feedback)
        with open(os.path.join(folder, "prompt.txt"), "w", encoding="utf-8") as f:
            f.write(prompt)
        try:
            reply, cost = author.write(prompt)
        except LearnError as e:
            record["stopped"] = str(e)
            break
        record["cost_usd"] = round(record["cost_usd"] + (cost or 0.0), 6)
        dearest = max(dearest, cost or 0.0)
        with open(os.path.join(folder, "reply.txt"), "w", encoding="utf-8") as f:
            f.write(reply)

        program = extract_code(reply)
        problem = check_program(program) if program else "the reply had no ```python block"
        if problem:
            score = {"passed": 0, "total": 0, "by_task": {}}
            feedback = f"The program was not run: {problem}"
        else:
            with open(os.path.join(folder, "program.py"), "w", encoding="utf-8") as f:
                f.write(program)
            run_dir = os.path.join(folder, "trials")
            rows = run_program_on(config, tasks, "program", folder, run_dir, debug_trials, parallel, seed)
            score = tally(rows)
            failed = {}
            for row in rows:
                if not row["success"]:
                    failed.setdefault(row["suite_task"], row)
            feedback = "\n\n".join(failed_case(row, run_dir) for row in failed.values()) or "Every case passed."
        record["rounds"].append({"round": number, "cost_usd": cost, "program": not problem, "problem": problem, **score})
        save()
        log(f"round {number}: {score['passed']}/{score['total']} debug cases, about ${record['cost_usd']:.2f} so far")
        if score["total"] and score["passed"] == score["total"]:
            break

    candidates = [r for r in record["rounds"] if r["program"]]
    if not candidates:
        record["stopped"] = record["stopped"] or "no round produced a program that could run"
        save()
        log(record["stopped"])
        return record
    best = max(candidates, key=lambda r: (r["passed"], -r["round"]))
    record["frozen_round"] = best["round"]
    shutil.copy(os.path.join(out_dir, f"round-{best['round']}", "program.py"), os.path.join(out_dir, "frozen.py"))
    save()
    log(f"froze the program from round {best['round']}; running it on held-out cases")
    rows = run_program_on(config, held_out_tasks(tasks), "frozen", out_dir, os.path.join(out_dir, "held-out"),
                          held_out_trials, parallel, seed + HELD_OUT_SEED_OFFSET)
    record["held_out"] = tally(rows)
    save()
    summary = report(record)
    with open(os.path.join(out_dir, "learn.md"), "w", encoding="utf-8") as f:
        f.write(summary + "\n")
    log(summary)
    return record


def report(record: dict) -> str:
    held = record["held_out"]
    lines = [f"## {record['model']}: debug rounds", "", score_table([r for r in record["rounds"] if r["total"]]), "",
             f"Frozen: round {record['frozen_round']}. About ${record['cost_usd']:.2f} in all."
             + (f" Stopped early: {record['stopped']}." if record["stopped"] else ""), "",
             "## Held-out cases, no model", "", "| task | passed |", "|---|---|"]
    lines += [f"| {t} | {p}/{n} |" for t, (p, n) in sorted(held["by_task"].items())]
    return "\n".join(lines + [f"| **all** | **{held['passed']}/{held['total']}** |"])
