"""The self-running tests: judging a press by the board's log, the board test, blocks, and the failure log."""
import math
import random

import pytest

pytest.importorskip("mujoco")
pytest.importorskip("PIL")

from k1_agent import bench as b  # noqa: E402
from k1_agent import blocks as bl  # noqa: E402
from k1_agent.client import K1Client  # noqa: E402
from k1_agent.lab import trials as tr  # noqa: E402
from k1_agent.lab.failures import FALSE_CLAIM, failures  # noqa: E402
from k1_agent.lab.store import Store  # noqa: E402
from k1_agent.primitives import Primitives  # noqa: E402
from k1_agent.sim import scene as sc  # noqa: E402
from k1_agent.sim import sophia  # noqa: E402
from k1_agent.sim.physics import COMMAND_STEPS, PHYSICS_POSES, PhysicsSim, World  # noqa: E402

BEAT, QUIET = ["alive 1", "alive 2"], []


def judge(button, before=BEAT, during=BEAT, after=BEAT, other=BEAT):
    port = b.PORTS[button]
    rest = "fpga" if port == "soc" else "soc"
    return b.judge_log(button, *({port: list(lines), rest: list(other)} for lines in (before, during, after)))["result"]


def test_a_press_is_judged_by_the_log():
    assert judge("sw1", during=[*BEAT, "button sw1 pressed (1)"]) == b.WORKED
    assert judge("sw1") == b.FAILED
    assert judge("sw1", during=["button sw2 pressed (1)"]) == b.FAILED
    assert judge("sw1", during=["button sw1 pressed (1)", "button sw2 pressed (1)"]) == b.FAILED
    assert judge("rst", during=["boot: chip started"]) == b.WORKED
    assert judge("rst", before=QUIET, during=QUIET, after=["boot: chip started"]) == b.WORKED       # it was off before
    assert judge("rst") == b.FAILED


def test_what_the_log_cannot_show_is_never_a_success():
    for answer in (judge("sw1", QUIET, QUIET, QUIET), judge("sw1", after=QUIET), judge("sw1", before=QUIET),
                   judge("sw1", during=["boot: chip started"]), judge("rst", during=["boot: chip started"] * 2),
                   judge("rst", before=["boot: chip started"], during=["boot: chip started"]), judge("rst", QUIET, QUIET, QUIET),
                   judge("sw8", other=["boot: chip started"])):
        assert answer == b.UNKNOWN


def test_the_lights_are_a_second_witness():
    silent, clear = {"result": b.UNKNOWN, "why": "", "silent": True}, {"result": b.UNKNOWN, "why": "", "silent": False}
    worked, failed = {"result": b.WORKED, "why": "", "silent": False}, {"result": b.FAILED, "why": "", "silent": False}
    says = lambda answer, lights: b.with_lights(answer, lights)["result"]       # noqa: E731
    assert says(silent, "confirmed") == b.WORKED and says(silent, "missed") == says(clear, "confirmed") == b.UNKNOWN
    assert says(worked, "missed") == says(failed, "confirmed") == b.UNKNOWN
    assert says(worked, "can't tell") == b.WORKED and says(failed, "missed") == b.FAILED


def test_every_verdict_on_simulated_presses_is_right():
    """Physics, saved poses that often miss, and faulty boards; the simulator knows what was really pressed."""
    rng, world, answers = random.Random(3), World(sc.Scene.from_spec("sophia").objects), set()

    def run(seconds):
        for _ in range(int(seconds / 0.002)):
            world.step()
    for trial in range(40):
        button = rng.choice(list(sophia.BUTTONS))
        fault = rng.choice(["", "", "dead_chip", "unplugged", "restarts", f"broken_{button}"])
        spec = {"scene": "sophia", "target": button, "seed": 7, "vary": {"position_mm": rng.choice([0, 1, 4])}}
        world.change({**tr.sample(spec, trial), "faults": [fault] if fault else []})
        world.place(PHYSICS_POSES["overview"]["joints"], 0.0)
        if fault != "dead_chip":
            world.board._booted(0.0)
        log = b.Log(world.board.read_serial)
        run(b.WATCH)
        before, script = log.new(), tr.make_script(world, spec, "taught")
        while not script.done:
            world.target, world.gripper = script.tick()
            for _ in range(COMMAND_STEPS):
                world.step()
        during = log.new()
        run(b.WATCH)
        answer = b.judge_log(button, before, during, log.new())
        pressed = {name for name, n in world.board.presses.items() if n}
        answers.add(answer["result"])
        if answer["result"] == b.WORKED:
            assert button in pressed and not fault.startswith("broken"), (trial, answer)
        elif answer["result"] == b.FAILED:
            assert pressed != {button} or fault.startswith("broken"), (trial, answer)
        if fault == "unplugged":
            assert answer["result"] == b.UNKNOWN
    assert answers == {b.WORKED, b.FAILED, b.UNKNOWN}


class FakeBoard:
    """A board without physics, for the test's decisions: `miss` presses of a button fail, `broken` ones always."""

    def __init__(self, miss=(), broken=(), dead=(), freeze_after=None, stuck=None):
        self.miss, self.broken, self.dead, self.freeze_after, self.stuck = list(miss), broken, dead, freeze_after, stuck
        self.on, self.lines, self.count = {"soc": False, "fpga": "fpga" not in dead}, {"soc": [], "fpga": []}, 0
        self.presses = []

    def say(self, port, text):
        self.count += 1
        self.lines[port].append((self.count, 0.0, text))

    def sleep(self, seconds):
        for port, on in self.on.items():
            if on:
                self.say(port, "alive 1")

    def read(self, port, after):
        return [line for line in self.lines[port] if line[0] > after]

    def press(self, button):
        if button == self.stuck:
            return {"pushed": False, "reason": "could not find the board"}
        self.presses.append(button)
        port = b.PORTS[button]
        if button in self.miss:
            self.miss.remove(button)
        elif button in b.RESETS.values() and port not in self.dead:
            self.on[port] = True
            self.say(port, "boot: chip started" if port == "soc" else "ready")
        elif self.on[port] and button not in self.broken:
            self.say(port, f"button {button} pressed (1)")
            if button == self.freeze_after:
                self.on[port], self.freeze_after = False, None
        return {"pushed": True, "lights": "can't tell"}


def board_test(**kind):
    board = FakeBoard(**kind)
    return board, b.BoardTest(board.press, board.read, sleep=board.sleep).run()


def results(report):
    return {r["button"]: r["result"] for r in report["buttons"]}


def test_a_healthy_board_passes_with_one_press_each():
    board, report = board_test()
    assert report["status"] == "passed" and not report["findings"] and board.presses == list(b.PORTS)
    board, report = board_test(miss=["sw2"])
    assert report["status"] == "passed" and board.presses.count("sw2") == 2


def test_a_broken_button_is_named_and_the_rest_still_tested():
    board, report = board_test(broken=("sw3",))
    assert report["status"] == "failed" and results(report)["sw3"] == b.FAILED and results(report)["sw9"] == b.WORKED
    assert board.presses.count("sw3") == b.TRIES and "suspect the button" in report["findings"][0]
    _, report = board_test(broken=("sw3",), miss=["sw8"])
    assert "suspect its aim" in report["findings"][0]


def test_a_chip_that_freezes_is_brought_back_and_reported():
    board, report = board_test(freeze_after="sw2")
    assert report["status"] == "failed" and "RST brought it back" in report["findings"][0]
    assert results(report)["sw4"] == b.WORKED and board.presses.count("rst") == 2


def test_it_asks_for_a_person_when_it_cannot_know():
    board, report = board_test(dead=("soc",))
    assert report["status"] == "needs a person" and results(report)["sw1"] == b.SKIPPED and results(report)["sw8"] == b.WORKED
    assert "sw1" not in board.presses
    _, report = board_test(dead=("soc", "fpga"))
    assert report["status"] == "needs a person" and "check the power" in report["findings"][0]
    board, report = board_test(stuck="sw2")
    assert report["status"] == "needs a person" and "could not find the board" in report["findings"][-1] and "sw3" not in board.presses
    with pytest.raises(ValueError):
        b.BoardTest(None, None, buttons=("sw7",))


# ---- blocks ----

def test_blocks_are_found_where_they_are():
    overview = PHYSICS_POSES["overview"]["joints"]
    with PhysicsSim(scene="tabletop") as sim:
        for change in ({}, {"x": 0.015, "y": -0.04, "yaw": 0.6, "light": 0.6}, {"x": -0.02, "y": 0.03, "yaw": -0.4, "light": 1.4}):
            sim.reset(overview, change=change)
            sim.image("wrist", max_age=0)
            look = bl.locate(sim.image("wrist", max_age=0)[1], sim.world.joints())
            x, y, _ = sim.position("red_block")
            assert bl.on_table(look) and math.dist((look["x"], look["y"]), (x, y)) < 0.002


def test_reach_puts_the_grip_point_there_pointing_down():
    joints = bl.reach(PHYSICS_POSES["overview"]["joints"], (0.29, 0.04, 0.05), 0.3)
    link6 = sc.forward(joints, bl.WRIST)["link6"]
    assert link6.point(bl.WRIST.grasp_offset) == pytest.approx([0.29, 0.04, 0.05], abs=1e-4) and link6.r[2][0] < -0.999
    assert bl.reach(joints, (0.9, 0.0, 0.05)) is None


def test_only_a_real_stack_is_taken_for_one():
    """The two views of a job's stack check, on blocks put there by hand."""
    joints = PHYSICS_POSES["overview"]["joints"]
    with PhysicsSim(scene="tabletop") as sim, K1Client(sim.url, sim.token) as client:
        for x, y, z, expected in ((0.0, 0.004, 0.0455, b.WORKED), (0.035, -0.05, 0.016, b.FAILED)):
            sim.reset(joints, change={"second": [0.01, -0.02, 0.4]})
            lying = sim.lying()
            blue = lying["blue_block"]
            lying["red_block"] = [blue[0] + x, blue[1] + y, z, 1, 0, 0, 0]
            sim.reset(joints, change={"lying": lying})
            client.wait_for(lambda s: s.get("ready"), timeout=3.0, after_seq=client.state_seq)
            look = bl.StackCheck(Primitives(client, allow_motion=True, max_steps=1000))
            assert look.look_at_stack()["result"] == expected and look.missing() == ""


def test_a_tower_counts_only_in_the_right_order():
    joints, spec = PHYSICS_POSES["overview"]["joints"], {"target": tr.TOWER, "scene": "tower"}
    with PhysicsSim(scene="tower") as sim, K1Client(sim.url, sim.token) as client:
        for order, expected in ((("green", "blue", "red"), b.WORKED), (("blue", "green", "red"), b.FAILED)):
            lying = {f"{color}_block": [0.26, -0.05, 0.0151 + 0.0302 * level, 1, 0, 0, 0] for level, color in enumerate(order)}
            sim.reset(joints, change={"lying": lying})
            client.wait_for(lambda s: s.get("ready"), timeout=3.0, after_seq=client.state_seq)
            look = bl.StackCheck(Primitives(client, allow_motion=True, max_steps=1000), ("green", "blue", "red"))
            found = look.look_at_stack()
            assert found["result"] == expected and look.missing() == "", found
            assert tr.judge(sim.world, spec)["ok"] == (expected == b.WORKED)


def test_a_tower_whose_lowest_block_hides_is_seen_from_another_side():
    """An AI really built this one, and the first two views don't show the green block."""
    lying = {"green_block": [0.2364, -0.10051, 0.01489, 0.98885, 0.00133, 0.00187, -0.14892],
             "blue_block": [0.24685, -0.10685, 0.04481, 0.94676, 0.00126, 0.00292, -0.32192],
             "red_block": [0.24569, -0.11343, 0.07478, 0.96538, 0.00154, 0.00284, -0.26081]}
    with PhysicsSim(scene="tower") as sim, K1Client(sim.url, sim.token) as client:
        sim.reset(PHYSICS_POSES["overview"]["joints"], change={"lying": lying})
        client.wait_for(lambda s: s.get("ready"), timeout=3.0, after_seq=client.state_seq)
        look = bl.StackCheck(Primitives(client, allow_motion=True, max_steps=1000), ("green", "blue", "red"))
        first, _ = look._look_from_two_places(look._find_all()["red"], 0.0)
        assert first["result"] == b.UNKNOWN and look.look_at_stack()["result"] == b.WORKED


def test_a_row_counts_only_if_it_is_one():
    joints, spec, order = PHYSICS_POSES["overview"]["joints"], {"target": tr.ROW, "scene": "tower"}, ("green", "blue", "red")
    lay = lambda *places: {f"{c}_block": [x, y, 0.0151, 1, 0, 0, 0] for c, (x, y) in zip(order, places)}      # noqa: E731
    with PhysicsSim(scene="tower") as sim, K1Client(sim.url, sim.token) as client:
        for lying, expected in ((lay((0.24, 0.15), (0.25, 0.07), (0.25, -0.01)), "worked"), (lay((0.24, 0.0), (0.24, 0.15), (0.25, 0.08)), "middle"),
                                (tr.standing(tr.BLOCKS[tr.ROW], 0.25, 0.0, 0.2), "stands on")):
            sim.reset(joints, change={"lying": lying})
            client.wait_for(lambda s: s.get("ready"), timeout=3.0, after_seq=client.state_seq)
            look = bl.RowCheck(Primitives(client, allow_motion=True, max_steps=1000), order, tr.not_in_a_row)
            found = look.look_at_stack()
            assert expected in found["result"] + found["why"] and look.missing() == "", found
            with sim._lock:
                assert tr.judge(sim.world, spec)["ok"] == (expected == b.WORKED)


def test_a_pick_needs_both_witnesses():
    table = {"seen": True, "pixel": [300, 100], "off": 0.4, "x": 0.3, "y": 0.0}
    held, gone = {"seen": True, "pixel": [285, 280], "off": 30.0}, {"seen": False}
    says = lambda *seen: bl.judge_pick(*seen)["result"]         # noqa: E731
    assert says(-0.0148, held, held) == b.WORKED
    assert says(-0.034, {**table, "pixel": [350, 220]}, table) == b.FAILED
    for unclear in ((-0.034, held, held), (-0.0148, held, table), (-0.0148, gone, gone), (None, held, held), (-0.034, gone, gone)):
        assert says(*unclear) == b.UNKNOWN
    assert bl.judge_place((0.3, 0.0), table)["result"] == b.WORKED and bl.judge_place((0.33, 0.0), table)["result"] == b.FAILED
    assert bl.judge_place((0.3, 0.0), held)["result"] == bl.judge_place((0.3, 0.0), gone)["result"] == b.UNKNOWN


# ---- the failure log ----

def test_failures_that_come_back_are_told_from_rare_and_solved_ones(tmp_path):
    store = Store(str(tmp_path / "x"), str(tmp_path / "none"))
    ai = "claude-code:x"

    def run(target, outcomes, note="", model=ai, skills="old", claimed=False):
        spec = {"version": 2, "name": "t", "scene": "sophia", "target": target, "trials": 5, "models": [model]}
        key = store.new_run(spec, {"skills": skills})
        for trial, outcome in enumerate(outcomes):
            store.add_row(key, {"model": model, "trial": trial, "ok": outcome == "ok", "outcome": outcome, "claimed": claimed, "wall_s": 1.0})
        store.update_run(key, note=note)
    run("rst", ["missed"] * 4, claimed=True)
    run("sw1", ["missed", "ok"])
    run("sw2", ["missed"] * 5, note="INVALID: a bug")
    run("sw3", ["missed"] * 5, model="taught")
    run("sw4", ["missed"], model="exact")
    for fault in ("broken_sw8", ""):
        key = store.new_bench({"kind": "board", "fault": fault, "versions": {}})
        store.save_bench(key, {**store.bench(key), "status": "failed", "steps": [{"button": "sw8", "result": b.FAILED}] * 3})
    log = {(f["task"], f["kind"]): f for f in failures(store, "new")}
    assert set(log) == {("sophia/rst", "missed"), ("sophia/rst", FALSE_CLAIM), ("sophia/sw1", "missed"), ("sophia/sw4", "missed"),
                        ("board test/sw8", b.FAILED)}
    assert "Comes back" in log["sophia/rst", "missed"]["advice"] and log["sophia/rst", "missed"]["retest"]
    assert "too rare" in log["sophia/sw1", "missed"]["advice"] and "Perfect sight" in log["sophia/sw4", "missed"]["advice"]
    assert log["board test/sw8", b.FAILED]["times"] == 3                # the board with a fault on purpose doesn't count
