"""The Lab: experiments, runs with several models (a stand-in for Claude Code), and its page's server."""
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

pytest.importorskip("mujoco")
pytest.importorskip("PIL")

from k1_agent.cli import load_config  # noqa: E402
from k1_agent.lab import benchmark as bm  # noqa: E402
from k1_agent.lab import coordinator as co  # noqa: E402
from k1_agent.lab import learning as ln  # noqa: E402
from k1_agent.lab import trials as tr  # noqa: E402
from k1_agent.lab.server import LabServer  # noqa: E402
from k1_agent.lab.store import SHARED, Store, compare  # noqa: E402
from k1_agent.pricing import Pricing  # noqa: E402
from k1_agent.sim import scene as sc  # noqa: E402
from k1_agent.sim.physics import PHYSICS_POSES, World  # noqa: E402

GOOD, LIAR, BROKEN = "claude-code:good", "claude-code:liar", "claude-code:broken"
RST = {"version": 2, "name": "RST", "scene": "sophia", "target": "rst", "trials": 6,
       "vary": {"position_mm": 3, "angle_deg": 3}, "models": ["taught", "exact"]}
SUITE = {"version": 1, "name": "Both scenes", "trials": 2, "models": ["taught", "exact"], "tasks": [
    {"name": "Press RST", "level": "easy", "scene": "sophia", "target": "rst"},
    {"name": "Pick", "level": "medium", "scene": "tabletop", "vary": {"position_mm": 10}}]}
# Stands in for Claude Code. `good` asks a question and presses RST with the saved poses, `liar` does nothing and says it
# did, `slow` never ends, `broken` can't start, as when the plan's limit is reached (until a file says it is over).
FAKE_CLAUDE = '''
import json, os, sys, time
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "subscriptionType": "test"}))
    sys.exit()
def say(**event):
    print(json.dumps(event), flush=True)
model = args[args.index("--model") + 1]
if model == "broken" and not os.path.exists(os.path.join(os.path.dirname(__file__), "mended")):
    say(type="result", subtype="success", is_error=True, result="usage limit reached")
    sys.exit(1)
from k1_agent.client import K1Client
from k1_agent.cli import load_config
from k1_agent.primitives import Primitives
from k1_agent.trace import Trace
from k1_agent.web_operator import WebOperator
server = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["k1"]["args"]
config = load_config(server[server.index("--config") + 1])
assert args[args.index("--setting-sources") + 1] == "project" and not os.path.exists("AGENTS.md")
if model.startswith("pupil"):
    import argparse
    from k1_agent.cli import make_toolbox
    flags = argparse.Namespace(allow_motion="--allow-motion" in server, allow_enable=False, max_steps=None, profile="teach")
    with K1Client(server[server.index("--url") + 1], os.environ["K1_WEB_TOKEN"]) as client:
        tools = make_toolbox(config, flags, client, Trace(config["runs_dir"], "mcp"))
        skills = [s["name"] for s in tools.skills.list()]
        if "can't try it" in args[args.index("-p") + 1]:           # zero-shot
            assert "practice_check" not in tools.available() and not tools.call("go_pose", {"name": "home"})[0]["ok"]
            assert ("SKILLS FROM OTHER TASKS" in args[args.index("-p") + 1]) == bool(skills)
            code = tools.call("read_skill", {"name": skills[0]})[0]["program"] if skills else "def run(k1): return {'task_done': None}"
            tools.call("save_skill_draft", {"name": "written", "markdown": "Run it.", "code": code})
        elif config.get("practice"):
            assert skills in ([], ["both"]) and "practice_check" in tools.available() and "k1.go_pose" in args[args.index("-p") + 1]
            assert tools.call("practice_check", {})[0]["what_happened"] == "missed"
            bad = tools.call("practice_program", {"code": "def run(k1): return k1.go_home()", "layouts": 1})[0]["tries"]
            assert [t["task_done"] for t in bad] == [False]
            code = """def run(k1):
    for button in ("rst", "sw1"):
        for name in ("above", "near", "press", "near", "above"):
            k1.go_pose(name + "_" + button)
            k1.wait(0.5)
    k1.wait(0.5)
    said = [line["text"] for line in k1.read_console(200)["lines"]]
    return {"task_done": "boot: chip started" in said and "button sw1 pressed (1)" in said, "evidence": said[-5:]}
"""
            good = tools.call("practice_program", {"code": code, "layouts": 1})[0]["tries"]
            assert good[0]["task_done"] and good[0]["layout"] == 3 and good[0]["program_said"] == "done", good
            assert ("practice_steps" in tools.available()) == config["practice"]["record"] == ("practice_steps" in args[args.index("-p") + 1])
            if config["practice"]["record"]:
                record = tools.call("practice_steps", {"layout": 3})[0]
                assert "go_pose" in record["lines"][0] and "above_rst" in record["lines"][0] and " ok " in record["lines"][0], record
                step, picture = tools.call("practice_step", {"layout": 3, "step": 1})
                assert step["args"]["name"] == "above_rst" and len(step["joints_after"]) == 6 and picture[:2] == bytes([255, 216])
                assert '"home"' in tools.call("practice_steps", {"layout": 2})[0]["lines"][0]
                assert not tools.call("practice_step", {"layout": 3, "step": 999})[0]["ok"] and not tools.call("practice_steps", {"layout": 9})[0]["ok"]
            liar = "def run(k1): return {'task_done': True}"
            if model == "pupil-slow" and not skills:
                code = liar
            if model == "pupil-dear":
                code = liar
                assert tools.call("practice_program", {"code": liar, "layouts": 1})[0]["tries"][0]["false_success"]
            assert tools.call("practice_new_layout", {})[0]["ok"]
            tools.call("save_skill_draft", {"name": "both", "markdown": "Run it.", "code": code})
        else:
            assert "practice_check" not in tools.available()
            if model == "pupil-tower":
                for pose, grip in (("above_a", 1.0), ("at_a", 0.0), ("above_a", 1.0)):
                    tools.call("go_pose", {"name": pose})
                    tools.call("set_gripper", {"value": grip})
            if skills:
                tools.call("run_skill", {"name": skills[0]})
            if model in ("pupil-job", "pupil-slow", "pupil-tower"):
                claim = {"type": "tool_use", "name": "mcp__k1__done", "input": {"success": True, "summary": "both pressed"}}
                say(type="assistant", message={"content": [claim]})
    if model == "pupil-dear":
        say(type="result", subtype="error_max_budget_usd", is_error=True, total_cost_usd=0.2, num_turns=3)
        sys.exit(1)
    say(type="result", subtype="success", result="ok", total_cost_usd=0.2, num_turns=3)
    sys.exit()
with K1Client(server[server.index("--url") + 1], os.environ["K1_WEB_TOKEN"]) as client:
    arm = Primitives(client, Trace(config["runs_dir"], "mcp"), allow_motion=True, max_step_rad=0.5)
    say(type="assistant", message={"content": [{"type": "text", "text": "I will look first."}]})
    arm.observe()
    known = arm.list_poses()["poses"]
    if model == "slow":
        time.sleep(60)
    arm.save_pose("left_by_a_trial")
    say(type="assistant", message={"content": [{"type": "text", "text": "poses at first: " + " ".join(known)}]})
    if model != "liar":
        assert "Nobody is here" in WebOperator(client).ask("Which button?")
        for name in ("above", "near", "press", "near", "above"):
            arm.go_pose(name + "_rst")
            time.sleep(0.4)
done = {"type": "tool_use", "name": "mcp__k1__done", "input": {"success": True, "summary": "pressed"}}
say(type="assistant", message={"content": [done]})
say(type="result", subtype="success", result="ok", total_cost_usd=0.5, num_turns=3)
'''


def test_experiments_are_checked():
    assert tr.check(RST)["seed"] == 1 and "prompt" not in tr.check(RST)
    for wrong in ({"name": " "}, {"scene": "moon"}, {"target": "red_block"}, {"models": []}, {"models": ["me"]},
                  {"models": ["taught", "taught"]}, {"models": ["program:x"]}, {"models": "taught"}, {"trials": 0},
                  {"trials": 2.5}, {"trials": True}, {"vary": {"gravity": 1}}, {"vary": {"position_mm": 1000}},
                  {"version": 3}, {"vary": {"position_mm": float("nan")}}, {"models": [GOOD], "trials": 100},
                  {"models": [GOOD], "max_cost_usd": 0}, {"models": [GOOD], "at_once": 9}):
        with pytest.raises(tr.ExperimentError):
            tr.check({**RST, **wrong})
    ai = tr.check({**RST, "models": [GOOD], "target": "sw2"})
    assert "sw2" in ai["prompt"] and ai["max_cost_usd"] == 5


def test_files_of_the_first_version_still_work():
    old = {"version": 1, "name": "old", "scene": "sophia", "who": "exact"}
    assert tr.check(old)["models"] == ["exact"]
    assert tr.check({**old, "who": "ai", "model": GOOD, "trials": 2})["models"] == [GOOD]


def test_the_shared_experiments_are_valid(tmp_path):
    names = [n for n in os.listdir(SHARED) if n.endswith(".json")]
    assert names and len([e for e in Store(str(tmp_path)).experiments() if e["shared"]]) == len(names)


def test_suites_are_checked():
    suite = tr.check_suite(SUITE)
    assert suite == tr.check_suite(suite) and "prompt" not in suite["tasks"][0] and "max_cost_usd" not in suite
    task = SUITE["tasks"][0]
    for wrong in ({"name": ""}, {"tasks": []}, {"tasks": "all"}, {"tasks": [1]}, {"tasks": [task, task]}, {"tasks": [task] * 21},
                  {"version": 2}, {"models": []}, {"trials": 0}, {"tasks": [{**task, "name": " "}]}, {"tasks": [{**task, "target": "x"}]}):
        with pytest.raises(tr.ExperimentError):
            tr.check_suite({**SUITE, **wrong})
    ai = tr.suite_experiments(tr.check_suite({**SUITE, "models": [GOOD], "max_cost_usd": 3, "tasks": [{**task, "prompt": "Press it"}, SUITE["tasks"][1]]}))
    assert [e["name"] for e in ai] == ["Press RST (easy)", "Pick (medium)"] and {e["max_cost_usd"] for e in ai} == {3}
    assert ai[0]["prompt"] == "Press it" and ai[1]["prompt"] == tr.PROMPTS["tabletop"]


def test_the_shared_suites_levels_are_fair(tmp_path):
    """Perfect sight can do every level, so a miss is the model's; saved poses can do only the easy one."""
    suites = {s["id"]: s for s in Store(str(tmp_path)).suites()}
    levels = suites["full-benchmark"]["tasks"]
    assert len(levels) == 9 and all(t in levels for t in suites["quick-check"]["tasks"])
    for spec, task in zip(tr.suite_experiments({**suites["full-benchmark"], "trials": 8, "seed": 5}), levels):
        blind, seeing = (tr.summary(tr.run_practice(spec, who))["ok"] for who in tr.BASELINES)
        assert seeing >= 7, spec["name"]
        if task["level"] == "easy" or task["scene"] == "sophia":
            assert blind == 8 if task["level"] == "easy" else blind <= 4, spec["name"]


def test_trials_repeat_and_one_setting_does_not_disturb_the_others():
    spec = tr.check(RST)
    assert tr.sample(spec, 3) == tr.sample(spec, 3) != tr.sample(spec, 4)
    assert tr.sample({**spec, "vary": {**spec["vary"], "motors": 0.2}}, 3)["x"] == tr.sample(spec, 3)["x"]
    xs = [tr.sample(spec, i)["x"] for i in range(200)]
    assert -0.003 <= min(xs) < -0.0025 and 0.0025 < max(xs) <= 0.003


def test_a_nudged_board_defeats_saved_poses_but_not_perfect_sight():
    spec = tr.check({**RST, "vary": {"position_mm": 8}})
    blind, seeing = (tr.summary(tr.run_practice(spec, who))["ok"] for who in tr.BASELINES)
    assert blind <= 2 and seeing == 6
    assert tr.summary(tr.run_practice({**spec, "vary": {}, "trials": 2}, "taught"))["ok"] == 2


def test_picking_up_a_turned_block():
    spec = tr.check({"name": "pick", "scene": "tabletop", "trials": 4, "models": ["exact"],
                     "vary": {"position_mm": 20, "angle_deg": 40}})
    assert tr.summary(tr.run_practice(spec, "exact"))["ok"] == 4


def test_the_likely_range():
    low, high = tr.likely_range(5, 10)
    assert low == pytest.approx(0.237, abs=0.001) and high == pytest.approx(0.763, abs=0.001)
    assert tr.likely_range(10, 10)[1] == 1.0 and tr.likely_range(0, 0) == (0.0, 1.0)


def test_comparison_counts_the_cost_but_not_the_score_of_broken_trials():
    row = {"model": GOOD, "claimed": True, "wall_s": 10.0, "cost_usd": 1.0}
    rows = [{**row, "trial": 0, "ok": True}, {**row, "trial": 1, "ok": False, "wall_s": 30.0},
            {**row, "trial": 2, "ok": False, "error": "usage limit"}, {**row, "trial": 2, "ok": False, "error": "x", "cost_usd": None}]
    line, = compare(tr.check({**RST, "models": [GOOD]}), rows)
    assert (line["ok"], line["trials"], line["seconds"], line["wrong_claims"]) == (1, 2, 20.0, 1)
    assert line["cost_usd"] == 3.0 and line["cost_per_success"] == 3.0 and line["unpriced"] == 1 and line["problem"] == "x"


def test_store(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "ours.json").write_text(json.dumps({**RST, "name": "Ours"}))
    store = Store(str(tmp_path / "x"), str(shared))
    key = store.save(RST)
    assert store.save({**RST, "name": "again"}, key) == key
    assert store.save({**RST, "name": "mine"}, "ours") != "ours"        # saving a shared one makes a copy
    assert [(e["name"], e["shared"]) for e in store.experiments()] == [("Ours", True), ("again", False), ("mine", False)]
    (tmp_path / "x" / "experiments" / "damaged.json").write_text("{")
    store.delete(key)
    assert len(store.experiments()) == 2

    run = store.new_run({**RST, "models": [GOOD]}, {})
    store.add_row(run, {"model": GOOD, "trial": 0, "ok": True, "claimed": True, "wall_s": 1.0, "cost_usd": 0.1})
    with open(os.path.join(store.run_dir(run), "rows.jsonl"), "a") as f:
        f.write('{"model": "cut o')                                     # the computer went down while writing
    assert store.run(run)["done"] == 1 and store.runs()[0]["total"] == 6
    os.makedirs(store.trial_dir(run, GOOD, 0))
    for bad in ("../../../run.json", "../../../../x.jpg", "nothing.jpg"):
        with pytest.raises(tr.ExperimentError):
            store.frame(run, GOOD, 0, bad)
    for bad in ("../secret", "", None, "A", ".."):
        with pytest.raises(tr.ExperimentError):
            store.run_dir(bad)
    store.delete_run(run)
    assert store.runs() == []


def test_store_keeps_suites_and_their_runs(tmp_path):
    store = Store(str(tmp_path / "x"), str(tmp_path / "none"))
    key = store.save(SUITE, suite=True)
    assert [s["id"] for s in store.suites()] == [key] and store.experiments() == []
    run = store.new_suite_run({**SUITE, "models": [GOOD]}, {})
    first, second = store.suite_run(run)["runs"]
    row = {"model": GOOD, "claimed": True, "wall_s": 1.0, "cost_usd": 1.0}
    for where, trial, ok in ((first, 0, True), (first, 1, True), (second, 0, False)):
        store.add_row(where, {**row, "trial": trial, "ok": ok})
    result = store.suite_run(run)
    assert (result["done"], result["total"]) == (3, 4) and [t["models"][0]["ok"] for t in result["tasks"]] == [2, 0]
    together, = result["models"]
    assert (together["ok"], together["trials"], together["cost_per_success"]) == (2, 3, 1.5)
    assert store.runs() == [] and store.suite_runs()[0]["done"] == 3    # its parts aren't listed on their own
    store.delete(key, suite=True)
    store.delete_suite_run(run)
    assert store.suites() == store.suite_runs() == [] and os.listdir(tmp_path / "x" / "runs") == []


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    folder = tmp_path_factory.mktemp("lab")
    script = folder / "fake.py"
    script.write_text(FAKE_CLAUDE)
    if os.name == "nt":
        command = folder / "fakeclaude.cmd"
        command.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        command = folder / "fakeclaude"
        command.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        command.chmod(0o755)
    config = load_config(None)
    config.update(experiments_dir=str(folder / "x"), claude_code={"command": str(command)},
                  codex={"command": "no-such-codex"}, lab_models=[GOOD, "codex:gpt-x"])

    with LabServer(config) as server:
        def ask(path, data=None, **headers):
            request = urllib.request.Request(f"{server.url}/{path}", None if data is None else json.dumps(data).encode(),
                                             {"Content-Type": "application/json", **headers})
            try:
                with urllib.request.urlopen(request) as response:
                    body = response.read()
                    return json.loads(body) if "json" in response.headers["Content-Type"] else body
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode()

        def wait(predicate, seconds=60):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                state = ask("api/state")
                if predicate(state):
                    return state
                time.sleep(0.1)
            raise AssertionError(f"timed out: {state}")

        wait(lambda s: s["models"])
        yield server, ask, wait, folder


def idle(state):
    return state["lab"]["state"] == "idle"


def test_only_this_computer(lab):
    server, ask, _, _ = lab
    assert ask("api/state", Host="tunnel.example.com")[0] == 403
    assert ask("api/do/stop", {}, Origin="https://other.example")[0] == 403
    assert ask("api/state", Origin=server.url)["lab"]["state"] == "idle"
    assert b"K1 Lab" in ask("") and ask("page/../server.py")[0] == 404


def test_models_say_why_they_are_not_ready(lab):
    _, ask, _, _ = lab
    good, codex = ask("api/state")["models"]
    assert good["ready"] and not codex["ready"] and "not installed" in codex["detail"]
    code, text = ask("api/do/run", {"experiment": {**RST, "models": ["codex:gpt-x"]}})
    assert code == 400 and "not installed" in text


def test_models_get_the_same_trials_and_the_simulator_judges(lab):
    _, ask, wait, _ = lab
    spec = {**RST, "trials": 2, "vary": {}, "models": ["taught", GOOD, LIAR], "at_once": 2, "prompt": "Press rst"}
    run = ask("api/do/run", {"experiment": spec})["id"]
    assert ask("api/do/run", {"experiment": spec})[0] == 400                 # one at a time
    wait(lambda s: any(w for w in s["lab"]["live"]))
    assert ask("api/live/0/arm")[:2] == b"\xff\xd8" and ask("api/live/7/arm")[0] == 404
    wait(idle)
    result = ask(f"api/runs/{run}")
    assert result["done"] == result["total"] == 6 and result["note"] == ""
    taught, good, liar = result["models"]
    assert (taught["ok"], good["ok"], liar["ok"]) == (2, 2, 0)
    assert (good["wrong_claims"], liar["wrong_claims"]) == (0, 2) and good["cost_per_success"] == 0.5
    changes = {(r["trial"], json.dumps(r["change"])) for r in result["rows"]}
    assert len(changes) == 2                                                # the same two worlds for all three

    at, which = f"api/runs/{run}/", "?" + urllib.parse.urlencode({"model": GOOD, "trial": 1})
    steps = ask(at + "steps" + which)["steps"]
    assert steps[0]["text"] == "I will look first." and [s.get("tool") for s in steps].count("go_pose") == 5
    assert steps[-1]["tool"] == "done"
    for row in result["rows"]:                                              # nothing a trial saved reaches the next one
        if row["model"] != "taught":
            which_one = urllib.parse.urlencode({"model": row["model"], "trial": row["trial"]})
            first = next(s["text"] for s in ask(at + "steps?" + which_one)["steps"] if "poses at first" in s.get("text", ""))
            assert "press_rst" in first and "left_by_a_trial" not in first
    frame = next(s["frame"] for s in steps if s.get("frame"))
    assert ask(at + "frame" + which + "&name=" + urllib.parse.quote(frame))[:2] == b"\xff\xd8"
    assert ask(at + "frame" + which + "&name=../../run.json")[0] == 404


def test_limits_errors_and_going_on(lab):
    server, ask, wait, folder = lab
    spec = {**RST, "trials": 2, "vary": {}, "models": [BROKEN, LIAR], "max_cost_usd": 0.4}
    run = ask("api/do/run", {"experiment": spec})["id"]
    wait(idle)
    result = ask(f"api/runs/{run}")
    # one try with the broken model (it isn't tried again), one trial of the other, then the limit
    assert result["done"] == 1 and "spending limit" in result["note"] and "usage limit reached" in result["note"]
    assert "usage limit" in result["models"][0]["problem"] and result["models"][0]["trials"] == 0
    (folder / "mended").touch()
    ask("api/do/resume", {"id": run, "max_cost_usd": 50})
    wait(idle)
    result = ask(f"api/runs/{run}")
    assert result["done"] == 4 and result["note"] == "" and result["models"][0]["ok"] == 2
    assert result["models"][0]["problem"] == "" and result["experiment"]["max_cost_usd"] == 50


def test_a_suite_shares_one_limit_and_goes_on(lab):
    _, ask, wait, _ = lab
    suite = {**SUITE, "models": ["exact", GOOD], "max_cost_usd": 1.4}
    assert ask("api/do/run-suite", {"experiment": {**suite, "models": ["codex:gpt-x"]}})[0] == 400
    key = ask("api/do/run-suite", {"experiment": suite})["id"]
    assert ask("api/do/delete-suite-run", {"id": key})[0] == 400            # not while it runs
    wait(idle, 90)
    result = ask(f"api/suite-runs/{key}")
    # $0.50 a trial: trial 1 of both tasks, then trial 2 of the first; the limit counts all tasks together
    assert "spending limit" in result["note"] and [t["models"][1]["trials"] for t in result["tasks"]] == [2, 1]
    part = result["tasks"][0]["run"]
    assert ask("api/do/resume", {"id": part})[0] == ask("api/do/delete-run", {"id": part})[0] == 400
    ask("api/do/resume-suite", {"id": key, "max_cost_usd": 9})
    wait(idle, 90)
    result = ask(f"api/suite-runs/{key}")
    assert result["done"] == result["total"] == 8 and result["note"] == ""
    # the stand-in only knows how to press RST, so it presses in one scene and lifts nothing in the other
    assert [[m["ok"] for m in t["models"]] for t in result["tasks"]] == [[2, 2], [2, 0]]
    exact, good = result["models"]
    assert exact["ok"] == 4 and (good["ok"], good["trials"], good["cost_per_success"]) == (2, 4, 1.0)
    library = ask("api/library")
    assert key in [r["id"] for r in library["suite_runs"]] and part not in [r["id"] for r in library["runs"]]
    ask("api/do/delete-suite-run", {"id": key})
    assert ask(f"api/runs/{part}")[0] == 400


def test_stop_and_replay(lab):
    server, ask, wait, _ = lab
    run = ask("api/do/run", {"experiment": {**RST, "models": ["taught", "claude-code:slow"]}})["id"]
    wait(lambda s: any(w for w in s["lab"]["live"]))
    time.sleep(2)
    assert ask("api/do/delete-run", {"id": run})[0] == 400                  # not while it runs
    began = time.monotonic()
    ask("api/do/stop", {})
    wait(idle, 15)
    assert time.monotonic() - began < 10
    result = ask(f"api/runs/{run}")
    assert result["note"] == "stopped" and result["done"] == 6 and result["models"][1]["trials"] == 0

    rows = [r for r in result["rows"] if r["model"] == "taught"]
    assert {r["ok"] for r in rows} == {True, False}
    for ok in (True, False):                                                # watching a trial shows what happened in it
        row = next(r for r in rows if r["ok"] == ok)
        ask("api/do/replay", {"id": run, "model": "taught", "trial": row["trial"]})
        assert wait(idle)["lab"]["replayed"] == row["outcome"]
    assert ask("api/do/replay", {"id": run, "model": "claude-code:slow", "trial": 0})[0] == 400
    ask("api/do/delete-run", {"id": run})
    assert run not in [r["id"] for r in ask("api/library")["runs"]]


def test_a_test_that_runs_by_itself(lab):
    """Two rounds with the block, checked by the test itself; the simulator's truth stands beside each answer."""
    server, ask, wait, _ = lab
    for wrong in ({"kind": "tea"}, {"kind": "blocks", "rounds": 0}, {"kind": "blocks", "seed": "1"}, {"kind": "board", "fault": "on fire"}):
        assert ask("api/do/run-bench", wrong)[0] == 400
    key = ask("api/do/run-bench", {"kind": "blocks", "rounds": 2, "seed": 1})["id"]
    assert ask("api/do/run-bench", {"kind": "board"})[0] == 400 and ask("api/do/delete-bench", {"id": key})[0] == 400       # busy
    wait(idle, 150)
    report = ask(f"api/bench/{key}")
    assert report["status"] == "passed", report
    assert [(s["round"], s["action"]) for s in report["steps"]] == [(1, "pick"), (1, "place"), (2, "pick"), (2, "place")]
    assert [s["really"].split(",")[0] for s in report["steps"]] == ["in the gripper", "on the table"] * 2
    assert ask("api/library")["benches"][0]["id"] == key and ask(f"api/bench/{key}/0")[0] == 404
    assert "failures" in ask("api/failures")

    key = ask("api/do/run-bench", {"kind": "board"})["id"]
    wait(lambda s: s["lab"]["live"] and s["lab"]["live"][0].get("bench"))
    time.sleep(2)
    ask("api/do/stop", {})
    assert not wait(idle, 30)["lab"].get("error") and ask(f"api/bench/{key}")["status"] == "stopped"
    ask("api/do/delete-bench", {"id": key})
    assert ask(f"api/bench/{key}")[0] == 400


def test_a_sequence_of_buttons_counts_only_in_order():
    spec = tr.check({**RST, "target": "rst+sw1", "vary": {}, "trials": 1})
    assert "rst, then sw1" in tr.check({**spec, "models": [GOOD]})["prompt"]
    assert [r["outcome"] for r in tr.run_practice(spec, "exact")] == ["ok"]
    backwards, both = tr.World(tr.sc.Scene.from_spec("sophia").objects), {**spec, "target": "sw1+rst"}
    backwards.board._order = ["rst", "sw1"]
    assert tr.judge(backwards, both) | {"force": 0} == {"ok": False, "outcome": "pressed rst, then sw1", "bumps": 0, "force": 0}
    for wrong in ("rst+rst", "rst+", "rst+sw7"):
        with pytest.raises(tr.ExperimentError):
            tr.check({**RST, "target": wrong})


def test_learning_specs_are_checked():
    spec = ln.check({"task": "two-buttons", "models": [GOOD]})
    assert (spec["target"], spec["tries"], spec["seed"]) == ("rst+sw1", 3, 201) and ln.check(spec) == spec
    for wrong in ({"models": ["exact"]}, {"seed": 7}, {"practice_seed": 200}, {"tries": 0}, {"learn_usd": 0}, {"models": []}):
        with pytest.raises(tr.ExperimentError):
            ln.check({**spec, **wrong})
    each = ln.check({**spec, "max_model_usd": 15, "tries": 5, "max_trial_usd": 1})
    assert each["max_model_usd"] == 15 and ln.check(each) == each
    with pytest.raises(tr.ExperimentError, match="per model"):
        ln.check({**each, "max_model_usd": 10})


def test_learning_from_first_tries_to_tries_again(lab):
    """A model that can't do it, practises, writes a skill, and a fresh one that only has that skill."""
    server, ask, wait, _ = lab
    assert ask("api/do/run-learning", {"learning": {"task": "tea", "models": [GOOD]}})[0] == 400
    spec = {"task": "two-buttons", "vary": {}, "models": ["claude-code:pupil", "claude-code:pupil-dear"], "tries": 1, "at_once": 2,
            "max_trial_usd": 0.3, "learn_usd": 1, "max_model_usd": 1.5, "max_cost_usd": 3, "checks": 2}
    key = ask("api/do/run-learning", {"learning": spec})["id"]
    assert not wait(idle, 150)["lab"].get("error")
    result = ask(f"api/learning/{key}")
    assert result["finished"], result
    good, liar = result["models"]
    assert (good["first"]["ok"], good["again"]["ok"], good["again"]["trials"]) == (0, 1, 1), good
    assert [s["name"] for s in good["skills"]] == ["both"] and "go_pose" in good["skills"][0]["program"]
    assert [p["outcome"] for p in good["practice"]["layouts"]] == ["missed", "missed", "ok", "missed"]
    assert (good["first"]["program_runs"], good["again"]["program_runs"], good["again"]["program_false_successes"]) == (0, 1, 0)
    assert (liar["again"]["ok"], liar["again"]["program_runs"], liar["again"]["program_false_successes"]) == (0, 1, 1), liar
    assert [(m["alone"]["program"], m["alone"]["ok"], m["alone"]["trials"], m["alone"]["false_successes"]) for m in (good, liar)] == [
        ("both", 2, 2, 0), ("both", 0, 2, 2)]
    assert result["models"][0]["practice"]["budget"] == 1 and liar["again"]["false_successes"] == 0      # the program lied, not the AI
    assert result["cost_usd"] == pytest.approx(1.2) and not os.path.exists(os.path.join(server.config["skills_dir"], "both.md"))
    steps = ask(f"api/runs/{result['practice']}/steps?model=claude-code%3Apupil&trial=0")["steps"]
    assert any(s.get("tool") == "practice_program" and s["ok"] for s in steps)
    assert ask("api/library")["learnings"][0]["id"] == key and result["first"] not in [r["id"] for r in ask("api/library")["runs"]]
    assert ask("api/do/delete-run", {"id": result["first"]})[0] == ask("api/do/resume", {"id": result["first"]})[0] == 400

    ask("api/do/delete-learning", {"id": key})
    assert ask("api/library")["learnings"] == [] and ask(f"api/runs/{result['practice']}")[0] == 400

    key = ask("api/do/run-learning", {"learning": {**spec, "max_cost_usd": 0.7}})["id"]      # two tries, then too little for practice
    wait(idle, 60)
    result = ask(f"api/learning/{key}")
    assert not result["finished"] and "spending limit" in result["note"] and result["cost_usd"] <= 0.7


def finished_benchmark(ask, wait, key):
    assert not wait(idle, 240)["lab"].get("error")
    return ask(f"api/benchmark/{key}")


def test_a_benchmark(lab):
    """Practice with and without the record; then the program it wrote helps on a task the model can't try, and runs alone."""
    server, ask, wait, _ = lab
    spec = {"tasks": ["two-buttons"], "spread": 0, "models": ["claude-code:pupil"], "repeats": 1, "checks": 2, "learn_usd": 1, "max_cost_usd": 1.1, "at_once": 2, "must_write": True,
            "conditions": [{"name": "plain", "record": False}, {"name": "record"}]}
    planned = ask("api/do/plan-benchmark", {"benchmark": spec})
    assert (planned["practices"], planned["most_usd"], planned["tests"]) == (2, 2, 4) and any("limit of $1.1" in w for w in planned["warnings"])
    key = ask("api/do/run-benchmark", {"benchmark": spec})["id"]
    result = finished_benchmark(ask, wait, key)
    assert not result["finished"] and "spending limit" in result["note"] and result["cost_usd"] <= 1.1
    ask("api/do/resume-benchmark", {"id": key, "max_cost_usd": 4})
    result = finished_benchmark(ask, wait, key)
    assert result["finished"] and result["reference"] == {"two-buttons": {"ok": 2, "tests": 2}}, result
    assert [(v["condition"], v["mean"], v["tests"], v["false_successes"], v["complete"]) for v in result["lines"]] == [("plain", 1, 2, 0, True), ("record", 1, 2, 0, True)]
    assert result["cost_usd"] == pytest.approx(0.4) and "go_pose" in result["lines"][1]["tasks"]["two-buttons"]["sessions"][0]["skills"][0]["code"]
    library = ask("api/library")
    assert library["benchmarks"][0]["id"] == key and result["runs"]["two-buttons"] not in [r["id"] for r in library["runs"]]
    assert ask("api/do/delete-run", {"id": result["runs"]["two-buttons"]})[0] == 400

    refs = [c["ref"] for c in ask("api/skill-choices")["skills"]]
    same, single = f"practised:{key}/two-buttons/1", next(r for r in refs if r.startswith("session:"))
    assert same in refs
    zero = {**spec, "how": "write", "max_cost_usd": 2, "conditions": [{"name": "no skills"}, {"name": "with skills", "skills": [same]}]}
    result = finished_benchmark(ask, wait, ask("api/do/run-benchmark", {"benchmark": zero})["id"])
    assert [(v["condition"], v["mean"]) for v in result["lines"]] == [("no skills", 0), ("with skills", 1)], result
    assert result["lines"][1]["tasks"]["two-buttons"]["sessions"][0]["practice"]["known"] == ["both"]

    alone = {**spec, "how": "test", "models": [], "conditions": [{"name": "the first", "skills": [single]}]}
    result = finished_benchmark(ask, wait, ask("api/do/run-benchmark", {"benchmark": alone})["id"])
    assert result["finished"] and (result["cost_usd"], result["lines"][0]["mean"], result["lines"][0]["model"]) == (0, 1, bm.NO_AI)
    with urllib.request.urlopen(f"{server.url}/api/benchmarks.csv?ids={key}") as response:
        lines = response.read().decode().splitlines()
    assert lines[0].split(",") == list(bm.FIELDS) and len(lines) == 4 and "claude-code,pupil,default,plain" in lines[1]
    ask("api/do/delete-benchmark", {"id": key})
    assert key not in [b["id"] for b in ask("api/library")["benchmarks"]] and ask(f"api/benchmark/{key}")[0] == 400


LEARN = {"tasks": ["two-buttons", "chip"], "models": [GOOD, "antigravity:gemini-4-neon@high"], "repeats": 2, "checks": 2, "admit_checks": 5,
         "conditions": [{"name": "nothing"}, {"name": "keeps", "keep": True}], "again": True}


def test_benchmarks_are_checked():
    clean = bm.check(LEARN)
    assert bm.check(clean) == clean and clean["again"] and bm.check({**LEARN, "conditions": None})["again"] is False
    for wrong in ({"tasks": []}, {"tasks": ["tea"]}, {"tasks": ["chip", "chip"]}, {"models": []}, {"models": ["exact"]}, {"models": ["me:x"]}, {"how": "x"}, {"seed": 7},
                  {"repeats": 0}, {"repeats": True}, {"practice_seed": 97}, {"spread": 9}, {"conditions": []}, {"conditions": [{"name": "a"}, {"name": "a"}]},
                  {"conditions": [{"name": "a", "skills": "x"}]}, {"name": "x" * 81}, {"how": "test"}, {"repeats": 10, "conditions": [{"name": str(i), "keep": True} for i in range(3)]}):
        with pytest.raises(tr.ExperimentError):
            bm.check({**LEARN, **wrong})
    assert not clean["must_write"] and bm.check({**LEARN, "must_write": True})["must_write"] and not bm.check({**LEARN, "must_write": True, "how": "write"})["must_write"]
    order = bm.sessions(clean, "chip")
    assert len({bm.identity(s) for s in order}) == len(order) == 8 and order[0]["model"] == GOOD and order[4]["condition"] == 1
    back = bm.sessions(clean, "chip", True)
    assert len(back) == 4 and {s["condition"] for s in back} == {1} and not {s["trial"] for s in back} & {s["trial"] for s in order}
    assert bm.of_task({**clean, "spread": 0.5}, "chip")["vary"] == {"position_mm": 2.5, "angle_deg": 2.5} and bm.of_task({**clean, "spread": 0.0}, "chip")["vary"] == {}


def test_a_plan_says_what_a_model_lacks():
    prices, plan = Pricing.load(), lambda *models: bm.plan({**LEARN, "models": list(models)}, prices)
    assert not any("priced" in w or "price" in w for w in plan("claude-code:some-new-model@high")["warnings"])
    warnings = " ".join(plan("codex:gpt-unheard-of")["warnings"])
    assert "no price" in warnings and "time limit" in warnings and "own default" in warnings
    for hopeless in ("antigravity:gemini-unheard-of@high", "gemini:gemini-4-argon@high"):
        with pytest.raises(tr.ExperimentError):
            plan(hopeless)


def test_scores_of_a_benchmark():
    spec = bm.check({**LEARN, "models": [GOOD], "tasks": ["two-buttons"], "again": False})
    who = lambda condition, repeat: {"task": "two-buttons", "model": GOOD, "condition": condition, "repeat": repeat, "again": False}  # noqa: E731
    row = {"cost_usd": 1.0, "wall_s": 60, "trial": 0}
    rows = [{**row, **who(0, 0), "program": "a"}, {**row, **who(0, 1), "program": None}, {**row, **who(1, 0), "program": None, "error": "limit"}]
    ran = [{**who(0, 0), "kind": "test", "layout": 0, "ok": True, "said": "done"}, {**who(0, 0), "kind": "test", "layout": 1, "ok": False, "said": "done"}]
    nothing, keeps = bm.summary(spec, rows, ran)
    cell = nothing["tasks"]["two-buttons"]
    assert ([s["score"] for s in cell["sessions"]], nothing["mean"], nothing["false_successes"], nothing["cost_usd"]) == ([0.5, 0.0], 0.25, 1, 1)      # no program: 0
    assert keeps["mean"] is None and not keeps["complete"]                                                                          # broke off: doesn't count
    assert bm.summary(spec, rows, ran[:1])[0]["tasks"]["two-buttons"]["sessions"][0]["score"] is None                               # tests still running


def test_what_is_learned_is_kept_only_if_it_works(tmp_path):
    store = Store(str(tmp_path))
    shelf = store.benchmarks
    library = tmp_path / "library"
    library.mkdir()
    (library / "old.md").write_text("---\ndescription: x\n---\nold")
    spec = {**LEARN, "models": [GOOD], "conditions": [{"name": "nothing"}, {"name": "keeps", "keep": True, "skills": ["library:old"]}]}
    for wrong in ("library:none", "library:../old", "session:x", "practised:x/chip/0", "tea"):
        with pytest.raises(tr.ExperimentError):
            shelf.new({**spec, "conditions": [{"name": "a", "skills": [wrong]}]}, {}, str(library))
    assert shelf.all() == [] and os.listdir(shelf.folder) == []
    key = shelf.new(spec, {}, str(library))
    about = shelf.about(key)
    for s in bm.sessions(about["spec"], "two-buttons"):
        store.add_row(about["runs"]["two-buttons"], {**s, "program": "press", "skills": ["press"], "cost_usd": 1.0, "wall_s": 1.0, "outcome": "wrote press"})
        folder = tmp_path / os.path.relpath(os.path.dirname(shelf.program(about, {**s, "program": "press"})), tmp_path)
        folder.mkdir(parents=True)
        (folder / "press.md").write_text("how")
        (folder / "press.py").write_text("def run(k1): pass")
        for layout in range(5):         # 4 of 5 is enough, a false "done" is not
            shelf.add_test(key, {**{k: s[k] for k in ("task", "model", "condition", "repeat", "again")}, "kind": "admit", "layout": bm.ADMIT_FROM + layout,
                                 "ok": layout > 0, "said": "done" if layout or s["repeat"] else "not done"})

    class FakeLab:
        pass
    FakeLab.store = store
    work = bm.Benchmark(FakeLab(), key)
    found = {(s["condition"], s["repeat"]): work._library(s, str(tmp_path / "now")) for s in bm.sessions(about["spec"], "chip")}
    assert found == {(0, 0): [], (0, 1): [], (1, 0): ["old", "two-buttons-press"], (1, 1): ["old"]}
    assert (tmp_path / "now").is_dir() and work.spent() == 4


def test_a_benchmark_waits_for_what_the_others_really_cost(tmp_path, monkeypatch):
    """Two may cost 6 each. With 12 as the limit the third has to wait until one is done, and then there is enough for it."""
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace

    store = Store(str(tmp_path / "x"))
    (tmp_path / "library").mkdir()
    at_once, most = [], []

    def practise(lab, spec, run, worker, model, budget, trial, **_):
        at_once.append(trial)
        most.append(len(at_once))
        time.sleep(0.2 + 0.5 * (trial == 1))
        at_once.remove(trial)
        return {"cost_usd": 1.0, "budget": budget, "skills": [], "wall_s": 1, "outcome": "wrote no skill"}

    def on_workers(lab, scene, count, work):
        with ThreadPoolExecutor(count) as pool:
            list(pool.map(work, range(count)))
        return ""
    monkeypatch.setattr(bm, "practise", practise)
    monkeypatch.setattr(bm, "on_workers", on_workers)
    lab = SimpleNamespace(store=store, _cancel=threading.Event())
    for limit, done, note in ((12, 3, ""), (6.5, 1, "paused at the spending limit of $6.5")):
        key = store.benchmarks.new({"tasks": ["chip"], "models": [GOOD], "repeats": 3, "max_cost_usd": limit}, {}, str(tmp_path / "library"))
        most.clear()
        assert bm.Benchmark(lab, key)._practice("chip", False) == note
        assert len(store.benchmarks.rows(store.benchmarks.about(key))) == done and max(most) == min(done, 2)


def test_results_of_repeated_practice_still_open(tmp_path):
    store = Store(str(tmp_path))
    run = store.new_run(tr.check({**RST, "target": "rst+sw1", "models": [GOOD], "max_cost_usd": 5}), {}, repeats="x")
    for trial, version in ((0, "plain"), (1, "record")):
        store.add_row(run, {"trial": trial, "repeat": 0, "version": version, "model": GOOD, "program": "p", "skills": [], "cost_usd": 1.0, "wall_s": 60, "outcome": "wrote p"})
    test = {"trial": 0, "ok": True, "said": "done", "outcome": "ok"}
    old = {"spec": {"task": "two-buttons", "model": GOOD, "name": "Old", "versions": ["plain", "record"], "repeats": 1, "checks": 1, "seed": 301},
           "started": "", "note": "", "finished": True, "versions": {}, "practice": run, "tests": {"1": {"program": "p", "rows": [test]}, "0": {"program": "p", "rows": [{**test, "ok": False}]}}}
    (tmp_path / "repeats" / "x.json").write_text(json.dumps(old))
    result = store.benchmarks.result("x")
    assert [(v["condition"], v["mean"]) for v in result["lines"]] == [("sees only the end result", 0), ("can look up every step", 1)] and result["old"]
    assert store.benchmarks.all()[0]["name"] == "Old" and len(store.benchmarks.table(["x"])) == 2
    store.benchmarks.delete("x")
    assert store.benchmarks.all() == []


def test_bringing_a_frozen_chip_back():
    spec = tr.check({**RST, "scene": "frozen-chip", "target": tr.CHIP, "trials": 12, "vary": {"position_mm": 5, "angle_deg": 5}})
    chips = [tr.sample(spec, i)["chip"] for i in range(200)]
    assert 0.2 < sum(c["healthy"] for c in chips) / 200 < 0.4 and {min(c["beats"] for c in chips), max(c["beats"] for c in chips)} == {5, 60}
    assert all(r["ok"] for r in tr.run_practice(spec, "exact"))
    blind = tr.run_practice({**spec, "vary": {}, "trials": 6}, "taught")        # it always presses and loads
    assert {r["healthy"] for r in blind} == {True, False}
    assert all(r["ok"] != r["healthy"] for r in blind) and {r["outcome"] for r in blind} == {"ok", "disturbed a healthy chip"}


@pytest.mark.parametrize("healthy", [True, False])
def test_the_chip_has_a_past(healthy):
    world = World(sc.Scene.from_spec("frozen-chip").objects)
    spec, board = tr.check({**RST, "scene": "frozen-chip", "target": tr.CHIP}), world.board
    world.change({"chip": {"beats": 7, "healthy": healthy}})
    world.place(PHYSICS_POSES["overview"]["joints"], 0.0)
    chip = [text for _, _, text in board.read_serial("soc")]
    assert chip[0] == "boot: chip started" and chip[-1] == ("alive 7" if healthy else "reading memory over SerialTL")
    outcome = lambda: tr.judge(world, spec)["outcome"]  # noqa: E731
    assert outcome() == ("ok" if healthy else "still hangs") and all(t >= 0 for _, t, _ in board.read_serial("fpga"))
    while world.data.time < 2.5:
        world.step()
    assert [text for _, _, text in board.read_serial("soc")][len(chip):] == (["alive 8", "alive 9"] if healthy else [])
    times = [t for _, t, _ in board.read_serial("fpga")]
    assert times == sorted(times)
    if healthy:
        assert board.load_program(2.5) is None and outcome() == "disturbed a healthy chip"
        return
    assert "halt" in board.load_program(2.5) and outcome() == "still hangs"
    board._pressed("rst", 2.6)
    assert outcome() == "reset, but not loaded"
    assert board.load_program(2.7) is None and outcome() == "ok"
    board._order.append("sw1")
    assert outcome() == "pressed sw1"


def test_building_a_tower():
    spec = tr.check({**RST, "scene": "tower", "target": tr.TOWER, "trials": 3, "seed": 1, "vary": {"position_mm": 15, "angle_deg": 45}})
    assert "green block at the bottom" in tr.check({**spec, "models": [GOOD]})["prompt"] and {"second", "third"} <= set(tr.sample(spec, 0))
    assert [r["outcome"] for r in tr.run_practice(spec, "exact")] == ["ok"] * 3
    usual = {"max_steps": 60, "program_timeout": 180}
    assert tr.room(spec, usual)["max_steps"] == 120 and tr.room({"target": tr.STACK}, usual) == tr.room({"target": "rst+sw1"}, usual) == usual


def test_taking_a_tower_apart():
    spec = tr.check({**RST, "scene": "tower", "target": tr.ROW, "trials": 3, "seed": 1, "vary": {"position_mm": 15, "angle_deg": 45}})
    lying = tr.sample(spec, 0)["lying"]
    assert "Take it apart" in tr.check({**spec, "models": [GOOD]})["prompt"] and list(lying) == ["green_block", "blue_block", "red_block"]
    assert lying["red_block"][:2] == lying["green_block"][:2] != tr.sample(spec, 1)["lying"]["green_block"][:2]
    assert [r["outcome"] for r in tr.run_practice(spec, "exact")] == ["ok"] * 3 and tr.room(spec, {"max_steps": 60, "program_timeout": 1})["max_steps"] == 120
    row = [(0.25, y) for y in (-0.08, 0.0, 0.08)]
    assert tr.not_in_a_row(row) == tr.not_in_a_row(row[::-1]) == "" and "middle" in tr.not_in_a_row([row[1], row[0], row[2]]) + tr.not_in_a_row([(0.25, 0.06), (0.25, 0.0), (0.25, 0.09)])
    assert "close" in tr.not_in_a_row([(0.25, -0.03), *row[1:]]) and "far" in tr.not_in_a_row([(0.25, -0.14), *row[1:]])
    assert "straight" in tr.not_in_a_row([row[0], (0.28, 0.0), row[2]])


def test_a_job_with_two_steps(lab, monkeypatch):
    """A stand-in moves the blocks as if by hand; the camera, the carrying over and the practice are the real ones, except
    that practice and the skill's test are only acted. The second step is learned, and the first one's skill stays."""
    server, ask, wait, _ = lab
    seen = []

    def trial(self, worker, run, spec, model, number, change):
        row = spec["target"] == tr.ROW
        with worker.sim._lock:
            at = {name: worker.sim.world.data.body(name).xpos.copy() for name in tr.BLOCKS[tr.ROW]}
        skills = [s["name"] for s in co.SkillLibrary(os.path.join(self.store.run_dir(run), "skills")).list()]
        seen.append((spec["target"], spec["prompt"], float(at["red_block"][2]), skills))
        if not row:
            worker.sim.reset(worker.sim.start_pose, change={"lying": tr.standing(tr.BLOCKS[tr.ROW], 0.24, 0.02, 0.3)})
        elif "stack-it-row" in skills:
            worker.sim.reset(worker.sim.start_pose, change={"lying": {n: [0.25, 0.08 * i - 0.08, 0.0151, 1, 0, 0, 0] for i, n in enumerate(tr.BLOCKS[tr.ROW])}})
        worker.client.wait_for(lambda s: s.get("ready"), timeout=3.0, after_seq=worker.client.state_seq)
        with worker.sim._lock:
            verdict = tr.judge(worker.sim.world, spec)
        return {"model": model, "trial": number, "change": change, **verdict, "claimed": True, "said": "done", "reason": "done", "wall_s": 1.0, "cost_usd": 0.1}

    def practise(lab_, spec, run, worker, model, budget, extra="", known=None):
        folder = os.path.join(lab_.store.trial_dir(run, model, 0), "skills", "pending")
        os.makedirs(folder)
        lab_.store.write_skill(folder, "stack-it", {"name": "stack-it", "description": "x"}, "Run it.", "def run(k1): pass")
        seen.append((spec["target"], extra, budget, None))
        return {"model": model, "trial": 0, "ok": True, "outcome": "wrote stack-it", "said": "", "wall_s": 60.0, "cost_usd": 0.2, "skills": ["stack-it"], "layouts": []}

    monkeypatch.setattr(type(server.lab), "_trial", trial)
    monkeypatch.setattr(co.ln, "practise", practise)
    monkeypatch.setattr(co.ln, "program_try", lambda lab_, spec, run, worker, model, code, number: {"trial": number, "ok": True, "outcome": "ok", "said": "done", "returned": "", "error": None})
    meta = {"name": "stack-it", "description": "builds the tower", "learned": {"job": "an earlier one", "by": GOOD, "task": "tower"}}
    server.store.learn("stack-it", meta, "Run it.", "def run(k1): return 1")
    steps = [{"task": "tower"}, {"task": "row", "prompt": "Lay them in a row"}]
    key = ask("api/do/run-job", {"job": {**{k: v for k, v in JOB.items() if k not in ("task", "vary")}, "steps": steps, "model": GOOD}})["id"]
    assert not wait(idle, 240)["lab"].get("error")
    job = ask(f"api/job/{key}")
    assert job["status"] == "done" and "All 2 steps" in job["note"], job["log"]
    assert [(e["step"], e["kind"]) for e in job["log"]] == [(0, "attempt"), (0, "step"), (1, "attempt"), (1, "decide"), (1, "practice"), (1, "test"), (1, "attempt"), (1, "done")]
    assert [(t["step"], t["ok"], t["done"]) for t in job["tries"]] == [(0, True, True), (1, False, False), (1, True, True)] and job["cost_usd"] == pytest.approx(0.5)
    first, second, practice, third = seen
    assert "step 1 of 2" in first[1] and "row" in first[1].split("later")[1] and second[1].startswith("Lay them in a row") and "Already done: Build a tower" in second[1]
    assert first[2] < 0.03 and second[2] > 0.06 and third[2] > 0.06                                    # the tower is where step 1 left it
    assert "for other tasks: stack-it" in practice[1] and "still stands on another one" in practice[1] and "The AIs that failed had it" not in practice[1]
    assert sorted(third[3]) == ["stack-it", "stack-it-row"] and "return 1" in co.SkillLibrary(server.store.learned_dir).read_code("stack-it")
    runs = {e["run"] for e in job["log"] if e.get("run")}
    assert len(runs) == 3 and ask("api/library")["jobs"][0]["name"] == "Build a tower of three blocks, then take the tower apart into a row"
    ask("api/do/delete-job", {"id": key})
    assert all(ask(f"api/runs/{run}")[0] == 400 for run in runs)
    for name in ("stack-it", "stack-it-row"):
        ask("api/do/forget-skill", {"name": name})


def test_a_tower_job_notices_a_missing_block(lab):
    server, ask, wait, _ = lab
    key = ask("api/do/run-job", {"job": {**JOB, "task": "tower", "model": GOOD, "fault": "blue_away"}})["id"]
    wait(idle, 90)
    job = ask(f"api/job/{key}")
    assert (job["status"], job["cost_usd"]) == ("needs a person", 0) and "blue block" in job["note"], job
    ask("api/do/delete-job", {"id": key})


def test_job_specs_are_checked():
    spec = co.check({"task": "two-buttons", "model": GOOD})
    assert (spec["target"], spec["attempts"], spec["checks"], co.needed(20)) == ("rst+sw1", 2, 20, 18) and co.check(spec) == spec
    assert spec["teacher"] == GOOD and co.check({**spec, "teacher": LIAR})["teacher"] == LIAR
    two = co.check({**{k: v for k, v in spec.items() if k != "steps"}, "steps": [{"task": "tower"}, {"task": "row", "prompt": "Lay them down"}], "fault": "blue_away"})
    assert co.check(two) == two and [s["target"] for s in two["steps"]] == [tr.TOWER, tr.ROW] and two["target"] == tr.TOWER
    assert co.step_spec(two, 1)["prompt"] == "Lay them down" and (co.step_spec(two, 0)["fault"], co.step_spec(two, 1)["fault"]) == ("blue_away", "")
    old = {k: v for k, v in spec.items() if k != "steps"}                                             # saved before there were steps
    assert co.check(old) == spec == co.step_spec(old, 0) and co.place_in_job(spec, 0) == ""
    for steps in ([{"task": "tower"}, {"task": "two-buttons"}], [{"task": "tea"}], [{}], "tower", [1], [{"task": "row"}] * 11):
        with pytest.raises(tr.ExperimentError):
            co.check({**spec, "steps": steps})
    spec = old
    for wrong in ({"teacher": "taught"}, {"teacher": "me"}, {"teacher": 1}, {"task": "tea"}, {"fault": "blue_away"}, {"model": "exact"}, {"model": None}, {"seed": 7}, {"attempts": 0}, {"fault": "haunted"}, {"max_cost_usd": 0.5},
                  {"rounds": True}):
        with pytest.raises(tr.ExperimentError):
            co.check({**spec, **wrong})


def test_what_the_board_says_about_its_setup():
    def lines(*texts):
        return [{"port": port, "time": i, "text": text} for i, (port, text) in enumerate(texts)]
    fine, boot = ("fpga", "alive 1"), ("soc", "boot: chip started")
    assert co.reported(lines(fine, boot, ("soc", "button sw1 pressed (1)"), ("fpga", "ready"))) == ["rst", "sw1", "fpga_rst"]
    assert co.setup_before(lines(fine)) == "" and "nothing arrives" in co.setup_before([]) and "nothing touches" in co.setup_before(lines(fine, boot))
    assert co.setup_after(lines(fine), lines(fine)) == "" == co.setup_after(lines(boot), lines(fine, ("soc", "alive 2")))
    assert "stopped responding" in co.setup_after(lines(boot), lines(fine)) and "silent" in co.setup_after(lines(boot), [])


def test_a_job_tells_a_cut_off_attempt_from_one_that_gave_up():
    def told(claimed, reason):
        return co.told({"claimed": claimed, "reason": reason})
    assert (told(True, "done"), told(False, "done")) == ("the AI said done", "the AI said not done")
    assert "cut off at its spending limit" in told(False, "budget") and "time ran out" in told(False, "timeout")
    assert "turns ran out" in told(False, "max_turns") and "without saying" in told(False, "no_done")


JOB = {"task": "two-buttons", "vary": {}, "max_trial_usd": 0.3, "learn_usd": 1, "max_cost_usd": 4, "checks": 5, "attempts": 1}


def test_a_job_learns_what_it_cannot_do_and_the_next_one_knows_it(lab):
    """The first practice gives a program that lies, which the test refuses; the second one is accepted."""
    server, ask, wait, _ = lab
    assert ask("api/do/run-job", {"job": {**JOB, "model": "exact"}})[0] == 400
    key = ask("api/do/run-job", {"job": {**JOB, "model": "claude-code:pupil-slow"}})["id"]
    assert not wait(idle, 200)["lab"].get("error")
    job = ask(f"api/job/{key}")
    assert job["status"] == "done", job["log"]
    assert [e["kind"] for e in job["log"]] == ["attempt", "decide", "practice", "test", "decide", "practice", "test", "attempt", "done"]
    assert [(t["ok"], t["claimed"], t["done"], t["saw"]) for t in job["tries"]] == [
        (False, True, False, "the board reported no button"), (True, True, True, "the board reported rst, then sw1")]
    assert [r["accepted"] for r in job["rounds"]] == [False, True] and [s["accepted"] for s in job["skills"]] == [False, True]
    assert job["cost_usd"] == pytest.approx(0.8) and not os.path.exists(os.path.join(server.config["skills_dir"], "both.md"))
    library = ask("api/library")
    assert [s["name"] for s in library["learned"]] == ["both"] and "accepted by rule" in library["learned"][0]["note"]
    assert job["attempts"] not in [r["id"] for r in library["runs"]] and ask("api/do/resume-job", {"id": key})[0] == ask("api/do/delete-run", {"id": job["attempts"]})[0] == 400

    again = ask("api/do/run-job", {"job": {**JOB, "model": "claude-code:pupil-job"}})["id"]             # knows it from the start
    wait(idle, 60)
    job = ask(f"api/job/{again}")
    assert (job["status"], job["started_with"], job["rounds"], len(job["tries"])) == ("done", ["both"], [], 1)
    ask("api/do/delete-job", {"id": key})
    assert [j["id"] for j in ask("api/library")["jobs"]] == [again] and len(ask("api/library")["learned"]) == 1
    ask("api/do/forget-skill", {"name": "both"})
    assert ask("api/library")["learned"] == [] and \
        len([f for f in os.listdir(os.path.join(server.store.learned_dir, "old")) if f.split("-")[-1] in ("both.md", "both.py")]) == 2


def test_a_skill_that_fails_on_the_bench_goes_back_to_practice_once(lab):
    """One AI works and never uses the skill, another one practises. Its skill passes the test twice and still fails here."""
    server, ask, wait, _ = lab
    assert ask("api/do/run-job", {"job": {**JOB, "model": LIAR, "teacher": "exact"}})[0] == 400
    key = ask("api/do/run-job", {"job": {**JOB, "model": LIAR, "teacher": "claude-code:pupil", "start_empty": True, "rounds": 5}})["id"]
    assert not wait(idle, 200)["lab"].get("error")
    job = ask(f"api/job/{key}")
    assert [e["kind"] for e in job["log"]] == ["attempt", "decide", "practice", "test"] * 2 + ["attempt", "needs a person"], job["log"]
    assert "Practising again" in job["log"][5]["text"] and "so did the one before" in job["note"] and not job["repairable"]
    assert [r["accepted"] for r in job["rounds"]] == [True, True] and [t["round"] for t in job["tries"]] == [0, 1, 2]
    assert {t["model"] for t in job["tries"]} == {LIAR} and job["cost_usd"] == pytest.approx(1.9)
    practice = server.store.rows(job["rounds"][1]["practice"])
    assert practice[0]["model"] == "claude-code:pupil" and "job: " in server.store.learned()[0]["note"]
    folder = server.store.trial_dir(job["rounds"][1]["practice"], "claude-code:pupil", 0)
    said = "".join(open(os.path.join(d, f), encoding="utf-8").read() for d, _, files in os.walk(folder) for f in files if f == "trace.jsonl")
    assert "failed 1 times" in said and "5 of 5 new layouts" in said and "AIs that failed on the bench had it" in said
    entry = next(j for j in ask("api/library")["jobs"] if j["id"] == key)
    assert (entry["model"], entry["teacher"]) == (LIAR, "claude-code:pupil")
    ask("api/do/forget-skill", {"name": "both"})


def test_a_job_asks_for_a_person_when_the_board_is_broken(lab):
    server, ask, wait, _ = lab
    key = ask("api/do/run-job", {"job": {**JOB, "model": GOOD, "fault": "unplugged"}})["id"]
    wait(idle, 60)
    job = ask(f"api/job/{key}")
    assert (job["status"], job["cost_usd"], job["tries"]) == ("needs a person", 0, []) and "USB" in job["note"]
    ask("api/do/resume-job", {"id": key, "repaired": True, "max_cost_usd": 1})                          # GOOD presses only RST
    wait(idle, 60)
    job = ask(f"api/job/{key}")
    assert job["status"] == "paused" and "spending limit" in job["note"] and job["tries"][0]["saw"].endswith("reported rst") and not job["tries"][0]["done"]


def test_a_stacking_job_uses_the_camera_and_goes_on_from_where_the_blocks_are(lab):
    server, ask, wait, _ = lab
    spec = {**JOB, "task": "stack", "model": "claude-code:pupil-tower", "fault": "blue_away", "attempts": 3}
    key = ask("api/do/run-job", {"job": spec})["id"]
    wait(idle, 60)
    job = ask(f"api/job/{key}")
    assert (job["status"], job["repairable"], job["cost_usd"]) == ("needs a person", True, 0) and "blue block" in job["note"]
    ask("api/do/resume-job", {"id": key, "repaired": True, "max_cost_usd": 1})
    wait(idle, 120)
    job = ask(f"api/job/{key}")         # it only lifts and drops the red block, and says it is done
    assert job["status"] == "paused" and [(t["claimed"], t["done"], t["ok"]) for t in job["tries"]] == [(True, False, False)] * 3, job["log"]
    start, later = (job["tries"][i]["lying"]["red_block"][:2] for i in (0, 1))
    assert job["tries"][1]["change"]["lying"]["red_block"][:2] == start != later


def test_a_job_asks_a_person_when_the_camera_cannot_tell(lab, monkeypatch):
    """The AI may be right, so this is no failed try and no reason to practise."""
    server, ask, wait, _ = lab
    monkeypatch.setattr(co.blocks.StackCheck, "look_at_stack", lambda self: {"result": co.bench.UNKNOWN, "why": "fog"})
    key = ask("api/do/run-job", {"job": {**JOB, "task": "stack", "model": "claude-code:pupil-tower", "attempts": 1}})["id"]
    wait(idle, 60)
    job = ask(f"api/job/{key}")
    assert (job["status"], job["repairable"], job["rounds"], len(job["tries"])) == ("needs a person", True, [], 1), job["log"]
    assert "camera can't tell" in job["note"] and job["log"][0]["text"].startswith("Not clear: the AI said done")
    ask("api/do/delete-job", {"id": key})


def test_a_job_pauses_when_the_ai_cannot_work_and_goes_on_later(lab):
    server, ask, wait, folder = lab
    if (folder / "mended").exists():
        (folder / "mended").unlink()            # an earlier test lets this AI work again
    key = ask("api/do/run-job", {"job": {**JOB, "model": BROKEN}})["id"]
    wait(idle, 60)
    job = ask(f"api/job/{key}")
    assert job["status"] == "paused" and "usage limit" in job["note"] and job["rounds"] == []           # not a failure of the arm
    key = ask("api/do/run-job", {"job": {**JOB, "model": "claude-code:slow"}})["id"]
    wait(lambda s: any(w.get("task", "").startswith("Press") for w in s["lab"]["live"]), 60)
    ask("api/do/stop", {})
    wait(idle, 30)
    assert (ask(f"api/job/{key}")["status"], ask(f"api/job/{key}")["note"]) == ("paused", "stopped")


def test_stacking_two_blocks():
    spec = tr.check({**RST, "scene": "tabletop", "target": "red_on_blue", "trials": 3, "vary": {"position_mm": 20, "angle_deg": 45}})
    assert "on top of the blue block" in tr.check({**spec, "models": [GOOD]})["prompt"]
    first, other = tr.sample(spec, 0), tr.sample({**spec, "target": "red_block"}, 0)
    assert {k: v for k, v in first.items() if k != "second"} == other and any(first["second"])         # both blocks move
    assert [r["outcome"] for r in tr.run_practice(spec, "exact")] == ["ok"] * 3

    world = tr.World(tr.sc.Scene.from_spec("tabletop").objects)
    world.change({})
    world.place(tr.PHYSICS_POSES["overview"]["joints"], 1.0)
    script = tr.make_script(world, spec, "exact")
    seen = []
    while not script.done:
        world.target, world.gripper = script.tick()
        for _ in range(tr.COMMAND_STEPS):
            world.step()
        seen.append(tr.judge(world, spec)["outcome"])
    assert [o for i, o in enumerate(seen) if i == 0 or o != seen[i - 1]][:2] == ["on the table", "still in the gripper"]
    assert seen[-1] == "ok" and tr.judge(world, {**spec, "target": "red_block"})["ok"]
