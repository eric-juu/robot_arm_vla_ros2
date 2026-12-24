"""Experiments in the physics simulator, and what the page adds to it (scenes, AI accounts, running experiments)."""
import json
import os
import sys
import time
import urllib.error
import urllib.request

import pytest

pytest.importorskip("mujoco")
pytest.importorskip("PIL")

from k1_agent import experiments as ex  # noqa: E402
from k1_agent.cli import load_config  # noqa: E402
from k1_agent.physics import PhysicsSim  # noqa: E402
from k1_agent.studio import add_studio  # noqa: E402

RST = {"name": "RST", "scene": "sophia", "target": "rst", "trials": 6, "vary": {"position_mm": 3, "angle_deg": 3}}
# stands in for Claude Code: signs in when told to, and presses RST with the saved poses
FAKE_CLAUDE = '''
import json, os, sys, time
signed_in, args = os.path.join(os.path.dirname(__file__), "signed-in"), sys.argv[1:]
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": os.path.exists(signed_in), "subscriptionType": "test"}))
elif args[:2] == ["auth", "login"]:
    print("If the browser didn't open, visit: https://example.com/sign-in?a=1", flush=True)
    time.sleep(1.5)
    open(signed_in, "w").close()
else:
    from k1_agent.client import K1Client
    from k1_agent.primitives import Primitives
    server = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["k1"]["args"]
    with K1Client(server[server.index("--url") + 1], os.environ["K1_WEB_TOKEN"]) as client:
        prims = Primitives(client, allow_motion=True, max_step_rad=0.5)
        for name in ("above", "near", "press", "near", "above"):
            prims.go_pose(name + "_rst")
            time.sleep(0.4)
    done = {"type": "tool_use", "name": "mcp__k1__done", "input": {"success": True, "summary": "pressed"}}
    print(json.dumps({"type": "assistant", "message": {"content": [done]}}), flush=True)
    print(json.dumps({"type": "result", "subtype": "success", "result": "ok"}), flush=True)
'''


def test_experiments_are_checked():
    assert ex.check(RST)["seed"] == 1
    for wrong in ({"name": " "}, {"scene": "moon"}, {"target": "red_block"}, {"who": "me"}, {"trials": 0}, {"trials": 2.5},
                  {"trials": True}, {"vary": {"gravity": 1}}, {"vary": {"position_mm": 1000}}, {"version": 2},
                  {"vary": {"position_mm": float("nan")}}, {"who": "ai", "trials": 100}):
        with pytest.raises(ex.ExperimentError):
            ex.check({**RST, **wrong})
    assert "sw2" in ex.check({**RST, "who": "ai", "target": "sw2"})["prompt"]


def test_trials_repeat_and_one_setting_does_not_disturb_the_others():
    spec = ex.check(RST)
    assert ex.sample(spec, 3) == ex.sample(spec, 3) != ex.sample(spec, 4)
    assert ex.sample({**spec, "vary": {**spec["vary"], "motors": 0.2}}, 3)["x"] == ex.sample(spec, 3)["x"]
    xs = [ex.sample(spec, i)["x"] for i in range(200)]
    assert -0.003 <= min(xs) < -0.0025 and 0.0025 < max(xs) <= 0.003


def test_a_nudged_board_defeats_saved_poses_but_not_perfect_sight():
    spec = ex.check({**RST, "vary": {"position_mm": 8}})
    blind, seeing = (ex.summary(ex.run_practice({**spec, "who": who}))["ok"] for who in ("taught", "exact"))
    assert blind <= 2 and seeing == 6
    assert ex.summary(ex.run_practice({**spec, "vary": {}, "trials": 2}))["ok"] == 2


def test_picking_up_a_turned_block():
    spec = ex.check({"name": "pick", "scene": "tabletop", "who": "exact", "trials": 4,
                     "vary": {"position_mm": 20, "angle_deg": 40}})
    assert ex.summary(ex.run_practice(spec))["ok"] == 4


def test_the_likely_range():
    low, high = ex.likely_range(5, 10)
    assert low == pytest.approx(0.237, abs=0.001) and high == pytest.approx(0.763, abs=0.001)
    assert ex.likely_range(10, 10)[1] == 1.0 and ex.likely_range(0, 0) == (0.0, 1.0)


def test_store(tmp_path):
    store = ex.Store(str(tmp_path))
    key = store.save(RST)
    assert store.save({**RST, "name": "again"}, key) == key and [e["name"] for e in store.experiments()] == ["again"]
    for bad in ("../secret", "", None, "A"):
        with pytest.raises(ex.ExperimentError):
            store.result(bad)
    (tmp_path / "results" / "damaged.json").write_text("{")
    result = store.add_result(ex.check(RST), [{"trial": 0, "ok": True, "outcome": "ok"}])
    assert [r["summary"]["ok"] for r in store.results()] == [1] and store.result(result)["rows"]
    store.delete("experiments", key)
    assert store.experiments() == []


@pytest.fixture(scope="module")
def studio(tmp_path_factory):
    folder = tmp_path_factory.mktemp("studio")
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
    config.update(experiments_dir=str(folder / "x"), runs_dir=str(folder / "runs"),
                  claude_code={"command": str(command)}, codex={"command": "no-such-codex"})
    sim = PhysicsSim(scene="tabletop", page=True, token="sim", max_velocity=0.5)
    runner = add_studio(sim, config)

    def ask(path, data=None, **headers):
        request = urllib.request.Request(
            f"{sim.url}/studio/{path}", None if data is None else json.dumps(data).encode(),
            {"Authorization": "Bearer sim", "Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(request) as response:
                return json.load(response)
        except urllib.error.HTTPError as e:
            return e.code

    def wait(predicate, seconds=40):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            state = ask("state")
            if predicate(state):
                return state
            time.sleep(0.1)
        raise AssertionError(f"timed out: {state}")

    with sim:
        sim.start_pose = sim.poses.get("overview")["joints"]
        sim.reset(sim.start_pose)
        runner.ai.refresh()
        yield sim, ask, wait


def idle(state):
    return state["run"]["state"] == "idle"


def test_only_this_computer_and_only_signed_in(studio):
    sim, ask, _ = studio
    assert ask("state", Authorization="") == 401
    assert ask("state", Host="tunnel.example.com") == 403
    assert ask("state", Origin="https://other.example") == 403
    assert ask("state", Origin=sim.url)["scene"]


def test_scene_run_and_replay(studio):
    sim, ask, wait = studio
    ask("do/scene", {"scene": "sophia"})
    assert wait(idle)["scene"] == "sophia" and "press_rst" in sim.poses.names() and "at_a" not in sim.poses.names()
    key = ask("do/save", {"experiment": RST})["id"]
    ask("do/run", {"id": key})
    assert ask("do/scene", {"scene": "empty"}) == 400                   # not while it runs
    result = ask(f"results/{wait(idle)['run']['result']}")
    assert result["summary"]["trials"] == 6 and {r["ok"] for r in result["rows"]} == {True, False}
    for ok in (True, False):                                            # watching a trial shows what happened in it
        row = next(r for r in result["rows"] if r["ok"] == ok)
        ask("do/replay", {"id": result["id"], "trial": row["trial"]})
        assert wait(idle)["run"]["replayed"] == row["outcome"]


def test_sign_in_and_an_ai_experiment(studio):
    sim, ask, wait = studio
    spec = {**RST, "name": "AI", "who": "ai", "model": "claude-code:sonnet", "trials": 2, "vary": {}}
    key = ask("do/save", {"experiment": spec})["id"]
    assert ask("do/run", {"id": key}) == 400                            # nobody is signed in
    ask("do/login", {"provider": "claude-code"})
    claude = wait(lambda s: s["ai"]["accounts"][0]["url"])["ai"]["accounts"][0]
    assert claude["signing_in"] and claude["url"] == "https://example.com/sign-in?a=1"
    assert "claude-code:sonnet" in wait(lambda s: s["ai"]["models"])["ai"]["models"]
    ask("do/run", {"id": key})
    result = ask(f"results/{wait(idle, 60)['run']['result']}")
    assert [(r["ok"], r["claimed"]) for r in result["rows"]] == [(True, True)] * 2

    ask("do/run", {"id": key})                                          # Stop ends the AI's task and the experiment
    wait(lambda s: sim.controller.snapshot()["goal"] != sim.start_pose)
    ask("do/cancel", {})
    assert "result" not in wait(idle, 15)["run"]


def test_a_key_stays_out_of_sight(studio, monkeypatch):
    _, ask, _ = studio
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert ask("do/key", {"provider": "anthropic", "key": "short"}) == 400
    ask("do/key", {"provider": "anthropic", "key": "test-key-1234567890"})
    state = ask("state")
    assert state["ai"]["keys"][0]["set"] and any(m.startswith("anthropic:") for m in state["ai"]["models"])
    assert "test-key" not in json.dumps(state)
    ask("do/key", {"provider": "anthropic", "key": ""})
    assert not ask("state")["ai"]["keys"][0]["set"] and "ANTHROPIC_API_KEY" not in os.environ
