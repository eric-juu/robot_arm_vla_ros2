"""The frozen-chip demo: a watchdog brings a hanging chip back, in the simulator and with made-up boards."""
import json
import threading
import time
import urllib.error
import urllib.request

import pytest

pytest.importorskip("mujoco")
pytest.importorskip("PIL")

from k1_agent import cli, rescue  # noqa: E402
from k1_agent.client import K1Client, StoppedByOperator  # noqa: E402
from k1_agent.primitives import Primitives  # noqa: E402
from k1_agent.cli import load_config  # noqa: E402
from k1_agent.sim import sophia  # noqa: E402
from k1_agent.sim.control_page import add_control  # noqa: E402
from k1_agent.sim.physics import PhysicsSim  # noqa: E402
from k1_agent.tools import ArmToolbox  # noqa: E402


def test_the_arm_rescues_the_chip(monkeypatch):
    monkeypatch.setattr(sophia, "HANG_AFTER", 3)
    with PhysicsSim(scene="frozen-chip", page=True, token="sim") as sim, K1Client(sim.url, sim.token) as client:
        sim.start_pose = sim.poses.get("overview")["joints"]
        sim.reset(sim.start_pose)
        client.wait_for(lambda s: s.get("ready"), 3, after_seq=client.state_seq)
        prims, said = Primitives(client, allow_motion=True), []
        assert "reload_program" in ArmToolbox(prims).available()
        assert Primitives(client).reload_program()["error"] == "safety_interlock"
        with pytest.raises(urllib.error.HTTPError):                                 # needs the token
            urllib.request.urlopen(urllib.request.Request(sim.url + "/program", method="POST"))
        sim.start_experiment()
        assert rescue.watch(prims, said.append, rescues=1) == [True]
        status = sim.board_status()
        assert status["chip"] == "running" and {k: n for k, n in status["presses"].items() if n} == {"rst": 1}
        assert status["bumps"] == 0 and any("can't stop the core" in line for line in said)
        with K1Client(sim.url, sim.token, role="human") as person:
            person.request({"type": "stop"})
            with pytest.raises(StoppedByOperator):                                  # also while it only watches
                rescue.watch(prims, said.append, sleep=lambda s: time.sleep(0.05), rescues=1)


class Board:
    """A stand-in for the primitives, with a chip that behaves as told."""

    def __init__(self, loads=(), counts=True, blocked=False):
        self.loads, self.counts, self.blocked = list(loads), counts, blocked
        self.poses, self.lines, self.said = [], [], []

    def read_console(self, lines):
        if self.lines and self.counts:
            self.lines.append({"port": "soc", "time": len(self.lines), "text": f"alive {len(self.lines)}"})
        return {"ok": True, "lines": list(self.lines)}

    def reload_program(self):
        if not self.loads.pop(0):
            return {"ok": False, "error": "not_loaded", "message": "the core hangs"}
        self.lines.append({"port": "soc", "time": len(self.lines), "text": "boot: chip started"})
        return {"ok": True}

    def go_pose(self, name):
        self.poses.append(name)
        return {"ok": False, "error": "not_reached", "message": "blocked"} if self.blocked else {"ok": True}

    def move_joint_delta(self, joint, delta):
        return {"ok": True}

    def note(self, text):
        self.said.append(text)


@pytest.mark.parametrize("board, saved, presses", [
    (Board(loads=[True]), True, 0),                         # the debugger was enough: the arm stays where it is
    (Board(loads=[False, True]), True, 1),
    (Board(loads=[False, False, True]), True, 2),
    (Board(loads=[False, False, False]), False, 2),
    (Board(loads=[False, True, True], counts=False), False, 2),     # loaded, but silent: that is no success
])
def test_only_a_counting_chip_is_rescued(monkeypatch, board, saved, presses):
    monkeypatch.setattr(rescue, "CHECK", 0.05)
    result = rescue.rescue(board, rescue.Console(board), lambda text: None, sleep=lambda s: None)
    assert result is saved and board.poses.count("press_rst") == presses
    assert ("rescued" in board.said[-1]) is saved


def test_a_blocked_arm_asks_for_a_person():
    board = Board(loads=[False], blocked=True)
    assert rescue.rescue(board, rescue.Console(board), lambda text: None, sleep=lambda s: None) is False
    assert board.poses == ["above_rst"] and "person" in board.said[-1]


def test_the_page_starts_and_ends_the_experiment(monkeypatch):
    monkeypatch.setattr(sophia, "HANG_AFTER", 3)
    sim = PhysicsSim(scene="frozen-chip", page=True, token="sim")
    add_control(sim, load_config(None))
    sim.start_pose = sim.poses.get("overview")["joints"]

    def ask(path, post=False, token="sim"):
        request = urllib.request.Request(f"{sim.url}/{path}", b"" if post else None, {"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(request) as response:
            return json.load(response)

    def until(phase, seconds=30):
        end = time.monotonic() + seconds
        while ask("control-state")["experiment"]["phase"] != phase:
            assert time.monotonic() < end, f"never {phase}: {ask('control-state')['experiment']}"
            time.sleep(0.05)
        return ask("control-state")["experiment"]

    with sim, K1Client(sim.url, sim.token) as client, K1Client(sim.url, sim.token, role="human") as person:
        sim.reset(sim.start_pose)
        threading.Thread(target=rescue.attend, args=(sim, Primitives(client, allow_motion=True), lambda text: None), daemon=True).start()
        with pytest.raises(urllib.error.HTTPError):
            ask("control-start", post=True, token="wrong")
        time.sleep(1)
        assert until("ready")["done"] == []
        ask("control-start", post=True)
        until("press")
        ask("control-start", post=True)                     # started over while the arm was on its way to RST
        until("running", 2)
        assert until("rescued")["done"] == ["froze", "debugger", "rst", "loaded", "rescued"]
        assert sim.board_status()["presses"]["rst"] == 1
        ask("control-start", post=True)
        until("running", 2)
        time.sleep(1)
        person.request({"type": "stop"})
        assert until("failed", 5)["why"] == "STOP was pressed"
        ask("control-start", post=True)                     # and a STOP doesn't spoil the next run
        until("rescued")
        ask("sim/reset", post=True)
        assert until("ready", 2)["done"] == []
        sim.switch_scene("empty")
        assert ask("control-state")["experiment"] is None


def test_rescue_needs_its_scene(capsys):
    assert cli.main(["sim", "sophia", "--rescue"]) == 1 and "frozen-chip" in capsys.readouterr().err
    assert cli.main(["sim", "frozen-chip", "--physics", "simple"]) == 1 and "--physics mujoco" in capsys.readouterr().err
