"""The Sophia Lake in the physics simulator: its buttons, pressed through the real k1_web server."""
import json
import time
import urllib.request

import pytest

mujoco = pytest.importorskip("mujoco")
pytest.importorskip("PIL")

from k1_agent import cli  # noqa: E402
from k1_agent.sim import sophia  # noqa: E402
from k1_agent.client import K1Client  # noqa: E402
from k1_agent.sim.physics import PhysicsSim, aim, build_model  # noqa: E402
from k1_agent.primitives import Primitives  # noqa: E402
from k1_agent.sim.scene import SCENES  # noqa: E402


@pytest.fixture(scope="module")
def running():
    with PhysicsSim(scene="sophia", page=True, token="sim") as sim, K1Client(sim.url, sim.token) as client:
        yield sim, client


@pytest.fixture
def arm(running):
    sim, client = running
    sim.start_pose = sim.poses.get("overview")["joints"]
    sim.reset(sim.start_pose)
    client.wait_for(lambda s: s.get("ready"), 3, after_seq=client.state_seq)
    return sim, Primitives(client, allow_motion=True, max_step_rad=0.5)


def press(prims, button):
    for pose in ("above", "near", "press", "near", "above"):
        prims.go_pose(f"{pose}_{button}")
        time.sleep(0.4)


def pressed(sim):
    return {name: n for name, n in sim.board_status()["presses"].items() if n}


def test_rst_reboots_the_chip_and_then_its_buttons_work(arm):
    sim, prims = arm
    assert sim.board_status()["lit"] == ["fpga_b red"] and sim.board_status()["chip"] == "not running"
    press(prims, "rst")
    time.sleep(1.0)
    status = sim.board_status()
    assert pressed(sim) == {"rst": 1} and status["chip"] == "running" and "soc_a green" in status["lit"]
    press(prims, "sw1")
    assert pressed(sim) == {"rst": 1, "sw1": 1} and "soc_a red" in sim.board_status()["lit"]


def test_going_from_button_to_button_clears_the_board(arm):
    """Lifting off, the arm sags: with "above" at 20 mm it crossed too low and came down on the card's socket."""
    sim, prims = arm
    press(prims, "sw1")
    press(prims, "fpga_rst")
    assert pressed(sim) == {"sw1": 1, "fpga_rst": 1}


def test_resetting_the_scene_resets_the_board(arm):
    sim, prims = arm
    press(prims, "rst")
    assert pressed(sim)
    urllib.request.urlopen(urllib.request.Request(sim.url + "/sim/reset", method="POST")).read()
    status = json.load(urllib.request.urlopen(sim.url + "/sim/board"))
    assert not any(status["presses"].values()) and status["log"] == [] and status["chip"] == "not running"


def test_the_board_can_be_moved_and_turned():
    board = {**SCENES["sophia"][0], "xyz": [0.27, 0.03, 0.0], "yaw": 0.3}
    model = build_model([board, SCENES["sophia"][1]])
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    for name, (x, y) in sophia.BUTTONS.items():
        where = data.geom(f"sophia/{name}").xpos
        assert where == pytest.approx(sophia.to_world(board, x, y, sophia.BUTTON_TOP / 2), abs=1e-6)
        aim(model, where)               # and the arm still reaches them all


def test_leds_light_up_in_the_model():
    model = build_model(SCENES["sophia"])
    board = sophia.SophiaLake(model)
    assert model.mat("sophia/fpga_b/red").emission == 1.0 and model.mat("sophia/soc_a/green").emission == 0.0
    board._pressed("rst", 0.0)
    data = mujoco.MjData(model)
    data.time = 1.1
    board.step(data)
    assert board.running and model.mat("sophia/soc_a/green").emission == 1.0


def test_the_simple_simulator_says_it_has_no_sophia(capsys):
    assert cli.main(["sim", "sophia", "--physics", "simple"]) == 1
    assert "--physics mujoco" in capsys.readouterr().err
