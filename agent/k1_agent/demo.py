"""
The public showcase (showcase/): the physics simulator as a page without a server, for GitHub Pages (`k1-agent demo OUT`).

MuJoCo's own browser build runs the very models this package builds (saved as .mjb), so there is one simulator. What
Python does around them (commands, the board's buttons, an experiment's trials) is repeated in showcase/sim.js with
the numbers exported here; tests/test_demo.py checks that both give the same trials the same outcome.
"""
import base64
import gzip
import hashlib
import io
import json
import os
import shutil
import tarfile
import tempfile
import urllib.request
from importlib.metadata import files

import mujoco

from k1_agent.lab import trials as ex
from k1_agent.sim import physics as ph
from k1_agent.sim import scene as sc
from k1_agent.sim import sophia
from k1_agent.sim.server import AGENT_DIR

PAGE = os.path.join(os.path.dirname(AGENT_DIR), "showcase")
# package -> (version, checksum from the npm registry, {file in it: where it goes})
LIBRARIES = {
    "@mujoco/mujoco": ("4.2.0", "qNtsCHBSppTgkiOwdowduAUfDvF5witRrKwTle3HAT2NI1+tpjFdRc/VuWaZzplfSUDvZ1mmiPfj28xZk/Jy3A==",
                       {"mujoco.js": "vendor/mujoco.js", "mujoco.wasm": "vendor/mujoco.wasm"}),
    "three": ("0.188.0", "GaivmqgAanchd5Jcw3qV2BY6HwWjkJsYDIuG7MHFNAiVFqrJJjgUtZR+wfCNNIfoWb7pFGcI5nywzfeyvCamYg==",
              {"build/three.module.js": "vendor/three.module.js", "build/three.core.js": "vendor/three.core.js",
               "examples/jsm/controls/OrbitControls.js": "vendor/OrbitControls.js", "LICENSE": "vendor/LICENSE.three"}),
    "@fontsource-variable/archivo": ("6.0.1", "e28Wt+ngitAEXLJ71rhouPdTuZx9NPD7rN8jOwEk4Y5ptb7dkXnnK6jsU3tGoN8HcGiFSBiSwPtW4UL7CQHyXw==",
                                     {"files/archivo-latin-standard-normal.woff2": "vendor/archivo.woff2", "LICENSE": "vendor/LICENSE.archivo"}),
}


def download(package: str) -> bytes:
    """The package's archive from the npm registry, checked against its known checksum."""
    version, checksum, _ = LIBRARIES[package]
    cache = os.path.join(tempfile.gettempdir(), f"k1-{package.split('/')[-1]}-{version}.tgz")
    if os.path.exists(cache):
        with open(cache, "rb") as f:
            data = f.read()
        if base64.b64encode(hashlib.sha512(data).digest()).decode() == checksum:
            return data
    url = f"https://registry.npmjs.org/{package}/-/{package.split('/')[-1]}-{version}.tgz"
    with urllib.request.urlopen(url, timeout=120) as response:
        data = response.read()
    if base64.b64encode(hashlib.sha512(data).digest()).decode() != checksum:
        raise ValueError(f"{url} isn't the file this program expects")
    with open(cache, "wb") as f:
        f.write(data)
    return data


def describe(world: ph.World, scene: str) -> dict:
    """Everything sim.js needs to know about a scene that isn't in the model."""
    model = world.model
    subject = world.subject()
    about = {
        "scene": scene, "timestep": ph.TIMESTEP, "command_steps": ph.COMMAND_STEPS, "speed": ex.SPEED,
        "command_period": ph.COMMAND_PERIOD, "q": [int(i) for i in world.q], "fingers": [int(i) for i in world.fingers],
        "dofs": [int(i) for i in world._dofs], "friction": [m[2] for m in ph.MOTORS],
        "finger_speed": ph.FINGER_SPEED, "finger_travel": ph.FINGER_TRAVEL_M, "closed": world._closed,
        "holds_stylus": world.holds_stylus, "link6": model.body("link6").id, "limits": ph.SIM_LIMITS,
        "overview": ph.PHYSICS_POSES["overview"]["joints"], "subject": {**subject, "yaw": subject.get("yaw", 0.0)},
        "changed": list(ph.World.CHANGED), "targets": ex.SCENES[scene], "vary": ex.VARY, "max_trials": ex.MAX_TRIALS,
        "wrist_camera": model.camera(ph.WRIST).id, "table": model.geom("table").id,
    }
    if scene == "sophia":
        about.update(
            body=model.body("sophia").id, size=sophia.SIZE, surface=sophia.SURFACE, buttons=sophia.BUTTONS,
            button_top=sophia.BUTTON_TOP, press=sophia.PRESS_FORCE, release=sophia.RELEASE_FORCE, settle=sophia.SETTLE,
            smoothing=sophia.SMOOTHING, approach=ph.APPROACH, inward=ph.INWARD, reach=ph.STYLUS_TIP,
            stylus=[model.geom(n).id for n in ("stylus/shaft", "stylus/tip")],
            plungers={model.geom(f"sophia/{n}").id: n for n in sophia.BUTTONS}, parts=world.board._parts,
            leds={f"{led} {color}": i for (led, color), i in world.board._materials.items()},
            red=sophia.RED, green=sophia.GREEN, off=sophia.OFF)
    else:
        body = model.body(subject["name"]).id
        about.update(body=body, qpos=int(model.jnt_qposadr[model.body_jntadr[body]]), pick=ex.PICK, reach=ex.GRIP_POINT,
                     lifted=ex.LIFTED)
    return about


def build(out: str):
    """Write the whole site to the folder `out`."""
    version = LIBRARIES["@mujoco/mujoco"][0]
    if mujoco.__version__ != version:
        raise ValueError(f"the demo needs MuJoCo {version}, the version of its browser library; this is "
                         f"{mujoco.__version__} (pip install mujoco=={version})")
    for folder in ("vendor", "models"):
        os.makedirs(os.path.join(out, folder), exist_ok=True)
    shutil.copytree(PAGE, out, dirs_exist_ok=True)         # the page, and its story (k1_agent/story.py)
    for package, (_, _, wanted) in LIBRARIES.items():
        with tarfile.open(fileobj=io.BytesIO(download(package))) as archive:
            for source, target in wanted.items():
                with open(os.path.join(out, target), "wb") as f:
                    f.write(archive.extractfile("package/" + source).read())
    # both licences ask for a copy next to what they cover
    license = next(f for f in files("mujoco") if f.name == "LICENSE" and "dist-info" in str(f))
    shutil.copy(license.locate(), os.path.join(out, "vendor", "LICENSE.mujoco"))
    shutil.copy(os.path.join(ph.DESCRIPTION, "LICENSE.NXROBO"), os.path.join(out, "models", "LICENSE.NXROBO"))
    for scene in ex.SCENES:
        world = ph.World(sc.Scene.from_spec(scene).objects)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "model.mjb")
            mujoco.mj_saveModel(world.model, path)
            with open(path, "rb") as f:
                data = f.read()
        with open(os.path.join(out, "models", scene + ".mjb.gz"), "wb") as f:
            f.write(gzip.compress(data, mtime=0))
        with open(os.path.join(out, "models", scene + ".json"), "w", encoding="utf-8") as f:
            json.dump(describe(world, scene), f)
    open(os.path.join(out, ".nojekyll"), "w").close()       # GitHub Pages: serve the files as they are
