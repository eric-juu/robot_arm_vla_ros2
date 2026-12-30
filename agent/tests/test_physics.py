"""The MuJoCo simulator (`k1-agent sim --physics mujoco`), driven through the real k1_web server."""
import io
import os
import time
import urllib.request

import pytest

pytest.importorskip("mujoco")
pytest.importorskip("PIL")

from k1_agent import vision  # noqa: E402
from k1_agent.client import K1Client  # noqa: E402
from k1_agent.sim.physics import ARM, PHYSICS_POSES, PhysicsSim, build_model  # noqa: E402
from k1_agent.primitives import Primitives  # noqa: E402
from k1_agent.sim.scene import SCENES  # noqa: E402

OVERVIEW = PHYSICS_POSES["overview"]["joints"]


@pytest.fixture(scope="module")
def running():
    with PhysicsSim(page=True, token="sim") as sim, K1Client(sim.url, sim.token) as client:
        yield sim, client


@pytest.fixture
def arm(running):
    sim, client = running
    sim.start_pose = OVERVIEW
    sim.reset(OVERVIEW)
    client.wait_for(lambda s: s.get("ready"), 3, after_seq=client.state_seq)
    return sim, Primitives(client, allow_motion=True, max_step_rad=0.5)


def test_friction_holds_the_block_until_the_gripper_opens(arm):
    sim, prims = arm
    assert prims.go_pose("above_a")["ok"] and prims.go_pose("at_a")["ok"]
    assert prims.set_gripper(0.0)["gripper_measured"] == pytest.approx(-0.018, abs=0.001)    # 30 mm apart: the block
    prims.go_pose("above_a")
    time.sleep(0.5)
    held = sim.position("red_block")
    assert held[2] > 0.06
    time.sleep(2)
    assert sim.position("red_block") == pytest.approx(held, abs=0.001)
    assert sim.position("blue_block") == pytest.approx([0.28, 0.08, 0.015], abs=0.002)
    prims.set_gripper(1.0)
    assert sim.position("red_block")[2] < 0.03
    assert prims.set_gripper(0.0)["gripper_measured"] < -0.033       # nothing there: they close all the way


def test_the_arm_can_push_a_block(arm):
    sim, prims = arm
    prims.go_pose("above_a")
    prims.go_pose("at_a")
    prims.move_joint_delta("shoulder_pan", 0.3)
    assert sim.position("red_block")[1] < -0.03 and sim.position("red_block")[2] == pytest.approx(0.015, abs=0.003)


def test_the_shoulder_stops_short_going_up_and_not_going_down(arm):
    """The one measured behaviour of the real motors (skills/pen-to-box.md)."""
    sim, prims = arm

    def short(delta):
        before = prims.client.state["commanded"][1]
        prims.move_joint_delta("shoulder_lift", delta)
        time.sleep(0.5)
        return before + delta - sim.arm[1]

    assert abs(short(-0.3)) < 0.02
    assert 0.02 < short(0.2) < 0.07


def test_a_released_arm_sinks_and_enabling_it_again_does_not_jump(arm):
    sim, _ = arm
    sim.controller.set_enabled(False)               # what the page's button does
    time.sleep(1.0)
    assert sim.arm[1] < OVERVIEW[1] - 0.2
    low = list(sim.arm)
    sim.controller.set_enabled(True)
    time.sleep(0.5)
    assert sim.arm == pytest.approx(low, abs=0.12)


def test_reset_in_the_middle_of_a_move(arm):
    sim, prims = arm
    prims.client.request({"type": "goal", "positions": [1.0, 0.2, 0.5, 0.0, 0.0, 0.0]})
    time.sleep(0.5)
    urllib.request.urlopen(urllib.request.Request(sim.url + "/sim/reset", method="POST")).read()
    time.sleep(1.0)
    assert sim.arm == pytest.approx(OVERVIEW, abs=0.03)
    assert sim.position("red_block") == pytest.approx([0.30, 0.0, 0.015], abs=0.001)


def test_cameras_and_page(arm):
    from PIL import Image
    sim, prims = arm
    wrist = prims.observe()["image"]
    red, blue = vision.find_color(wrist, "red")[0], vision.find_color(wrist, "blue")[0]
    assert blue["x"] < red["x"] < 340                   # the camera sits right of centre
    assert Image.open(io.BytesIO(sim.image(ARM)[1])).size == (640, 480)
    prims.move_joint_delta("shoulder_pan", 0.05)        # the real camera: about 25 px to the left
    time.sleep(0.5)                                     # a picture can be 0.12 s old, from the end of the move
    assert vision.find_color(prims.observe()["image"], "red")[0]["x"] == pytest.approx(red["x"] - 25, abs=10)
    page = urllib.request.urlopen(urllib.request.Request(sim.url + "/", headers={"Authorization": "Bearer sim"}))
    html = page.read().decode()
    assert "/arm.mjpeg" in html and "/sim/reset" in html


def test_it_keeps_real_time_while_both_videos_run(arm):
    sim, _ = arm
    started, simulated = time.monotonic(), sim.data.time
    while time.monotonic() - started < 3:
        sim.frame()
        sim.image(ARM, max_age=0.3)
        time.sleep(1 / 15)
    assert (sim.data.time - simulated) / (time.monotonic() - started) > 0.95


def test_a_scene_it_cannot_build_says_so():
    with pytest.raises(ValueError, match="--physics simple"):
        build_model(SCENES["bench"])


@pytest.mark.parametrize("scene", ["sophia", "tabletop"])
def test_the_camera_shows_what_a_trial_moved(scene):
    """Also when the camera was already drawing before the move, as in the Lab."""
    def brightness(sim):
        time.sleep(0.5)                     # longer than a picture is kept
        return vision.gray_region(sim.image("wrist")[1], 150, 80, 350, 180)["pixels"]

    with PhysicsSim(scene) as sim:
        sim.reset(OVERVIEW)
        before = brightness(sim)
        sim.reset(OVERVIEW, change={"x": 0.02, "y": 0.01, "yaw": 0.3})
        after = brightness(sim)
        sim.reset(OVERVIEW)
        again = brightness(sim)
    assert sum(abs(a - b) for a, b in zip(before, after)) / len(before) > 5
    assert sum(abs(a - b) for a, b in zip(before, again)) / len(before) < 2


def test_the_skill_presses_a_button_of_a_moved_board_and_checks_the_lights():
    from k1_agent.skills import SkillLibrary
    from k1_agent.tools import ArmToolbox

    with PhysicsSim("sophia", token="sim") as sim, K1Client(sim.url, "sim") as client:
        skills = SkillLibrary(os.path.join(os.path.dirname(__file__), "..", "skills"))
        box = ArmToolbox(Primitives(client, allow_motion=True), skills)
        sim.reset(OVERVIEW, change={"x": 0.012, "y": -0.008, "yaw": 0.15})
        client.wait_for(lambda s: s.get("ready"), 3, after_seq=client.state_seq)
        assert not box.run_skill("press-moved-button")["returned"]["ok"]        # it doesn't know which button
        for name, press in (("rst", "confirmed"), ("sw1", "confirmed")):        # the reset starts the chip
            assert box.go_pose("above_" + name)["ok"]
            said = box.run_skill("press-moved-button")["returned"]
            assert (said["ok"], said["button"], said["press"]) == (True, name, press), said
        with sim._lock:
            assert {k: n for k, n in sim.world.board.presses.items() if n} == {"rst": 1, "sw1": 1}
            assert sim.world.board.bumps == 0                                   # also not on the way up
    assert (said["moved_x_mm"], said["moved_y_mm"]) == pytest.approx((12, -8), abs=0.6)
