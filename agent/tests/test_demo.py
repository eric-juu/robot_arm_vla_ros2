"""The public demo's browser code gives the same trials the same outcome as Python. Needs Node, and the network once."""
import json
import shutil
import subprocess
import urllib.error

import pytest

mujoco = pytest.importorskip("mujoco")
pytest.importorskip("PIL")

from k1_agent import demo  # noqa: E402
from k1_agent.lab import trials as experiments  # noqa: E402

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
    for spec, browser in zip(specs, json.loads(out.stdout)):
        python = experiments.run_practice(spec, spec["models"][0])
        assert [(r["outcome"], r.get("bumps")) for r in browser] == [(r["outcome"], r.get("bumps")) for r in python]
        assert [r.get("force") for r in browser] == pytest.approx([r.get("force") for r in python], abs=0.11)
