"""The public demo's browser code gives the same trials the same outcome as Python. Needs Node, and the network once."""
import json
import math
import os
import shutil
import subprocess
import urllib.error

import pytest

mujoco = pytest.importorskip("mujoco")
pytest.importorskip("PIL")

from k1_agent import demo  # noqa: E402
from k1_agent.lab import trials as experiments  # noqa: E402

STORY = os.path.join(demo.PAGE, "story")


@pytest.mark.parametrize("name", ["old-38", "new-38"])
def test_a_recording_ends_as_it_says(name):
    from k1_agent.sim import physics, scene

    with open(os.path.join(STORY, name + ".json"), encoding="utf-8") as f:
        recording = json.load(f)
    world = physics.World(scene.Scene.from_spec("tower").objects)
    world.data.qpos[:] = [sum(change) / recording["scale"] for change in zip(*recording["frames"])]
    mujoco.mj_forward(world.model, world.data)
    verdict = experiments.judge(world, {"scene": "tower", "target": experiments.TOWER})
    assert verdict == {"ok": recording["ok"], "outcome": recording["outcome"]}
    assert recording["ok"] == (not name.startswith("old"))


@pytest.mark.parametrize("number", [1, 2, 3, 4])
def test_the_skill_really_found_the_board(number):
    with open(os.path.join(STORY, f"press-{number}.json"), encoding="utf-8") as f:
        recording = json.load(f)
    returned, change = recording["returned"], recording["change"]
    assert recording["ok"] and returned["press"] == "confirmed" and not recording["error"]
    assert [returned["moved_x_mm"], returned["moved_y_mm"]] == pytest.approx([1000 * change["x"], 1000 * change["y"]], abs=1)
    assert returned["turned_deg"] == pytest.approx(math.degrees(change["yaw"]), abs=1)
    assert [text for _, text in recording["events"]].count("rst pressed") == 1
    assert recording["lights"][-1][1] == ["fpga_b red", "soc_a green"]


@pytest.mark.parametrize("number", [1, 2, 3, 4])
def test_the_skill_really_stacked_the_block(number):
    from k1_agent.sim import physics, scene

    with open(os.path.join(STORY, f"stack-{number}.json"), encoding="utf-8") as f:
        recording = json.load(f)
    world = physics.World(scene.Scene.from_spec("tabletop").objects)
    world.data.qpos[:] = [sum(change) / recording["scale"] for change in zip(*recording["frames"])]
    mujoco.mj_forward(world.model, world.data)
    assert experiments.judge(world, {"scene": "tabletop", "target": experiments.STACK})["ok"]
    assert recording["ok"] and recording["returned"]["task_done"] is True and not recording["error"]


def test_everything_the_story_shows_is_there():
    with open(os.path.join(STORY, "story.json"), encoding="utf-8") as f:
        story = json.load(f)
    pictures = [p["image"] for attempt in story["job"]["attempts"] for p in attempt["pictures"]]
    assert pictures and all(os.path.isfile(os.path.join(STORY, p)) for p in pictures)
    assert {f"{n}.{e}" for n in ("job", "neon-old", "neon-new", "opus") for e in ("md", "py")} <= set(os.listdir(os.path.join(STORY, "skills")))
    assert [a["ok"] for a in story["job"]["attempts"]] == [False, False, True]
    assert (len(story["job"]["practice"]["outcomes"]), sum(story["job"]["test"])) == (70, 20)      # the page's text says so


RUN = """
import fs from "fs"; import zlib from "zlib";
const {default: load} = await import("./vendor/mujoco.js"), {World, runTrial, checkSpec} = await import("./sim.js");
const M = await load(), specs = JSON.parse(fs.readFileSync(0, "utf8")), all = [];
for (const raw of specs) {
  const about = JSON.parse(fs.readFileSync(`models/${raw.scene}.json`)), spec = checkSpec(raw, {[raw.scene]: about});
  const world = new World(M, new Uint8Array(zlib.gunzipSync(fs.readFileSync(`models/${raw.scene}.mjb.gz`))), about);
  all.push(Array.from({length: spec.trials}, (_, i) => runTrial(world, spec, i)));
}
console.log(JSON.stringify(all));
"""
# what the page draws in the board's recordings: how far (mm) the stylus is from the middle of RST and above it at its closest
REPLAY = """
import fs from "fs"; import zlib from "zlib";
const {default: load} = await import("./vendor/mujoco.js"), {World} = await import("./sim.js"), {Recording} = await import("./player.js");
const M = await load(), about = JSON.parse(fs.readFileSync("models/sophia.json")), all = [];
const world = new World(M, new Uint8Array(zlib.gunzipSync(fs.readFileSync("models/sophia.mjb.gz"))), about);
const tip = about.stylus[1], rst = Number(Object.entries(about.plungers).find(([, name]) => name === "rst")[0]);
for (const n of [1, 2, 3, 4]) {
  const tape = new Recording(JSON.parse(fs.readFileSync(`story/press-${n}.json`)));
  tape.prepare(world);
  let best = [0, Infinity], frames = 0;
  for (let i = 0; i < tape.count; i++) {
    tape.pose(world, i / tape.fps);
    const at = world.data.geom_xpos, size = world.model.geom_size, [x, y, z] = [0, 1, 2].map((k) => 1000 * (at[3 * tip + k] - at[3 * rst + k]));
    const aside = Math.hypot(x, y), gap = z - 1000 * (size[3 * tip] + size[3 * tip + 1] + size[3 * rst + 1]);
    if (aside < 0.8 && gap < 0.05) frames++;
    if (Math.hypot(aside, gap) < Math.hypot(...best)) best = [aside, gap];
  }
  all.push([...best, frames]);
}
console.log(JSON.stringify(all));
"""
SPECS = [
    {"name": "a", "scene": "sophia", "target": "rst", "trials": 8,
     "vary": {"position_mm": 2, "angle_deg": 2, "motors": 0.1, "friction": 0.2, "stylus_mm": 0.5}},
    {"name": "b", "version": 2, "scene": "sophia", "target": "sw2", "models": ["claude-code:sonnet", "exact"], "seed": 999_999, "trials": 5,
     "vary": {"position_mm": 10, "angle_deg": 10}},
    {"name": "c", "scene": "tabletop", "trials": 8, "vary": {"position_mm": 15, "angle_deg": 30}},
]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
@pytest.mark.skipif(mujoco.__version__ != demo.LIBRARIES["@mujoco/mujoco"][0], reason="another MuJoCo version")
def test_the_browser_repeats_pythons_trials(tmp_path):
    try:
        demo.build(str(tmp_path))
    except urllib.error.URLError as e:
        pytest.skip(f"can't download the browser libraries: {e}")
    assert (tmp_path / "vendor" / "LICENSE.mujoco").exists() and (tmp_path / "index.html").exists()
    (tmp_path / "run.mjs").write_text(RUN)
    specs = [experiments.check(s) for s in SPECS]
    specs[1]["models"] = ["exact"]            # the page runs the first model it can
    out = subprocess.run(["node", "run.mjs"], input=json.dumps(SPECS), cwd=tmp_path, capture_output=True, text=True,
                         timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    (tmp_path / "replay.mjs").write_text(REPLAY)
    replay = subprocess.run(["node", "replay.mjs"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert replay.returncode == 0, replay.stderr[-2000:]
    for number, (aside, gap, frames) in enumerate(json.loads(replay.stdout), 1):
        assert aside < 0.8 and gap < 0.05 and frames >= 3, f"press-{number}: the page doesn't show the tip on RST"
    for spec, browser in zip(specs, json.loads(out.stdout)):
        python = experiments.run_practice(spec, spec["models"][0])
        assert [(r["outcome"], r.get("bumps")) for r in browser] == [(r["outcome"], r.get("bumps")) for r in python]
        assert [r.get("force") for r in browser] == pytest.approx([r.get("force") for r in python], abs=0.11)
