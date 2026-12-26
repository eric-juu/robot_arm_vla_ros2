import json
import os
import sys

import pytest

from k1_agent.evals import evaluate as ev
from k1_agent.evals import taskgen
from k1_agent.cli import load_config
from k1_agent.evals.learn import ClaudeCodeAuthor, LearnError, held_out_tasks, learn

SUITE = os.path.join(ev.AGENT_DIR, "evals", "diagnosis-tasks.yaml")
CAREFUL = open(os.path.join(ev.PROGRAMS, "careful.py"), encoding="utf-8").read()
NEVER_NUDGES = CAREFUL.replace("NUDGES = (0.03, -0.03)", "NUDGES = ()")
SILENT = "def run(k1):\n    print('hello from the program')\n    return True\n"


def block(code):
    return f"Here it is.\n```python\n{code}\n```"


class Scripted:
    """Stands in for the model: replies in turn, and keeps every prompt."""

    def __init__(self, *replies, cost=0.01):
        self.replies, self.cost, self.prompts = list(replies), cost, []

    def write(self, prompt):
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply, self.cost


def tasks(ids="D5-nothing-wrong,D6-board-nudged"):
    return ev.select_tasks(ev.load_suite(SUITE), ids=ids)


def run(tmp_path, author, **kwargs):
    settings = dict(rounds=3, debug_trials=1, held_out_trials=1, parallel=2, log=lambda *_: None)
    return learn(load_config(None), tasks(), author, str(tmp_path / "learn"), **{**settings, **kwargs})


def test_repairs_until_every_case_passes_then_freezes_and_tests(tmp_path):
    author = Scripted("I have no program yet.", block("import os\ndef run(k1): pass"), block(NEVER_NUDGES), block(CAREFUL))
    record = run(tmp_path, author, rounds=4)
    assert [r["passed"] for r in record["rounds"]] == [0, 0, 1, 2]      # 3 of 4 used: stops at all passing
    assert record["rounds"][0]["problem"] == "the reply had no ```python block"
    assert "cannot import" in record["rounds"][1]["problem"]
    assert record["frozen_round"] == 4 and record["held_out"]["passed"] == 2
    folder = tmp_path / "learn"
    assert (folder / "frozen.py").read_text() == CAREFUL.strip()
    assert "Held-out" in (folder / "learn.md").read_text()
    assert json.load(open(folder / "learn.json"))["cost_usd"] == pytest.approx(0.04)

    # each round's feedback is about the last program, and tells the model what it needs
    assert "cannot import" in author.prompts[2]
    assert "This is round 4" in author.prompts[3] and "D6-board-nudged, a failed case" in author.prompts[3]
    assert "gray_region" in author.prompts[3] and "move_joints" in author.prompts[3]


def test_the_model_is_told_nothing_hidden(tmp_path):
    author = Scripted(block(SILENT), block(NEVER_NUDGES), block(NEVER_NUDGES))
    run(tmp_path, author)
    rows = [json.loads(line) for line in open(tmp_path / "learn" / "round-2" / "trials" / "results.jsonl")]
    hidden = {str(r["params"]["dy"]) for r in rows if "dy" in r["params"]}
    assert hidden
    assert "hello from the program" in author.prompts[1]            # what a failed case printed comes back
    for prompt in author.prompts:
        assert not any(value in prompt for value in hidden)
        for word in ("press_spots", "params", "heldout", "careful.py"):
            assert word not in prompt


def test_the_frozen_program_is_the_best_on_debug_cases(tmp_path):
    record = run(tmp_path, Scripted(block(SILENT), block(NEVER_NUDGES), block(SILENT)))
    assert [r["passed"] for r in record["rounds"]] == [0, 1, 0]
    assert record["frozen_round"] == 2 and record["held_out"]["total"] == 2
    assert "NUDGES = ()" in (tmp_path / "learn" / "frozen.py").read_text()


def test_held_out_cases_run_once_per_folder(tmp_path):
    run(tmp_path, Scripted(block(CAREFUL)))
    with pytest.raises(ev.EvalError):
        run(tmp_path, Scripted(block(CAREFUL)))


def test_the_cap_stops_a_round_that_could_pass_it(tmp_path):
    author = Scripted(block(SILENT), block(SILENT), block(SILENT), cost=1.0)
    record = run(tmp_path, author, max_cost_usd=1.5)
    assert len(author.prompts) == 1 and "cap" in record["stopped"] and record["frozen_round"] == 1


def test_a_failed_call_ends_the_rounds_and_keeps_the_best(tmp_path):
    record = run(tmp_path, Scripted(block(SILENT), LearnError("no reply after 900 s")))
    assert record["stopped"] == "no reply after 900 s" and record["frozen_round"] == 1 and record["held_out"]


def test_no_program_means_no_held_out_run(tmp_path):
    record = run(tmp_path, Scripted("no", "still no", "never"))
    assert record["frozen_round"] is None and record["held_out"] is None and record["stopped"]


def test_held_out_shifts_are_new_and_in_the_same_ranges():
    for task in ev.load_suite(SUITE):
        held = task.get("heldout") or {}
        for name, spec in held.items():
            debug = task["params"][name]
            debug = debug.get("cycle") or debug.get("choice")
            assert not set(spec["cycle"]) & set(debug)
            assert min(map(abs, debug)) * 0.8 <= min(map(abs, spec["cycle"])) and \
                max(map(abs, spec["cycle"])) <= max(map(abs, debug)) * 1.1


def test_held_out_tasks_get_the_held_out_shifts():
    original = tasks("D6-board-nudged")[0]
    task = held_out_tasks([original])[0]
    assert taskgen.instance(task, 1, 5)["params_used"]["dy"] == -0.0024
    assert taskgen.instance(original, 1, 5)["params_used"]["dy"] == -0.0025


def test_claude_code_author_reads_the_prompt_from_stdin_with_no_tools(tmp_path):
    fake = tmp_path / "fake_claude.py"
    fake.write_text("import json, os, sys\n"
                    "text = sys.stdin.read()\n"
                    "print(json.dumps({'result': json.dumps([text, sys.argv[1:], os.listdir('.')]), 'total_cost_usd': 0.25}))\n")
    author = ClaudeCodeAuthor("claude-opus-5-5", "high", [sys.executable, str(fake)])
    reply, cost = author.write("x" * 50000)
    text, argv, files = json.loads(reply)
    assert len(text) == 50000 and cost == 0.25 and files == []
    assert argv[argv.index("--tools") + 1] == "" and argv[argv.index("--effort") + 1] == "high"
    assert argv[argv.index("--model") + 1] == "claude-opus-5-5" and "--strict-mcp-config" in argv

    fake.write_text("print('{\"is_error\": true, \"result\": \"rate limited\"}')\n")
    with pytest.raises(LearnError, match="rate limited"):
        author.write("x")
    fake.write_text("import sys\nsys.stderr.write('not signed in')\n")
    with pytest.raises(LearnError, match="not signed in"):
        author.write("x")
