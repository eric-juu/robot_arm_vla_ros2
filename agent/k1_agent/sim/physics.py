"""
The simulated K1 with real physics (MuJoCo): `k1-agent sim --physics mujoco`.

The same k1_web server, page, limits and STOP as k1_agent.sim.server, with the arm behind them replaced: motors with limited
strength follow the commanded pose, blocks fall, slide and are held by friction, and a second camera shows the whole
arm on the page. The robot is k1_description's URDF; the wrist camera is scene.PHOTO_WRIST.

Where the numbers come from:
- joint geometry, masses and torque limits: the URDF (NXROBO's values)
- 20 targets per second: the driver's cap, measured on the real arm (k1_driver_py/throttle.py)
- SHOULDER and ELBOW stiffness and friction: a rough estimate from the notes in skills/pen-to-box.md and
  pick-marker-to-box.md. Lifting, the shoulder stopped 0.03 to 0.06 rad short; lowering, it stopped on target. With
  0.9 N m of gravity there, that takes about 40 N m/rad and 0.8 N m of friction.
- everything else (the small joints, damping, grip strength, block weight and friction): plausible guesses, to be
  replaced with measurements

The dev board of the "sophia" scene is k1_agent.sim.sophia.

Not modelled: the arm touching itself, the bench scene's board, and k1_agent.sim.server's faults (block, stall_gripper,
set_zero_shift, drop_held). The evaluations use k1_agent.sim.server.
"""
import asyncio
import glob
import io
import math
import os
import secrets
import re
import threading
import time

import mujoco
import numpy as np

from k1_agent.sim import scene as sc
from k1_agent.sim import sophia
from k1_agent.primitives import ARM_JOINTS
from k1_agent.sim.server import AGENT_DIR, FINGER_TRAVEL_M, PHOTO_POSES, SIM_LIMITS, SimServer

DESCRIPTION = os.path.join(os.path.dirname(AGENT_DIR), "ros2", "k1_description")
JOINTS = [f"joint{i}" for i in range(1, 7)]
FINGERS = ["joint_gripper_left", "joint_gripper_right"]
TIMESTEP = 0.002
COMMAND_PERIOD = 0.05
COMMAND_STEPS = round(COMMAND_PERIOD / TIMESTEP)
REPORT_PERIOD = 0.02
MAX_CATCH_UP = 0.1              # after a hiccup, let the simulation fall behind rather than race

# per joint: stiffness (N m/rad), damping (N m s/rad), friction (N m), torque limit (N m)
SMALL, LARGE = (40.0, 1.5, 0.2, 4.4), (40.0, 2.5, 0.8, 8.3)
MOTORS = [SMALL, LARGE, LARGE, SMALL, SMALL, SMALL]
ARMATURE = 0.02                 # the geared motor's own inertia, kg m^2
RELEASED_FRICTION = 0.05        # with the motors off the arm sinks, as the real one does
GRIP_FORCE = 10.0               # N per finger (the URDF's effort limit)
FINGER_SPEED = 0.08             # m/s
BLOCK_DENSITY = 600.0           # kg/m^3, wood
FRICTION = [1.0, 0.01, 0.0005]  # sliding, twisting, rolling
HARD = [2 * TIMESTEP, 1.0]      # contact softness: the stiffest that is stable, or the fingers sink into a block

# The stylus the gripper holds in the Sophia Lake scene: its fingers are ten times too wide for the buttons. It is fixed
# in the gripper, which stays shut on it: it can't slip or be dropped.
STYLUS_TIP = 0.145              # how far its tip is ahead of link6, m (the fingertips are at 0.120)
STYLUS_RADIUS, STYLUS_TIP_RADIUS = 0.0035, 0.001
# Heights over a button, mm. The joints all move at the same speed and so finish one after the other, which swings the
# tip sideways: only a short move from "near" goes down straight. The motors give, so pressing means aiming below the
# button. "above" is high because the arm sags when it lifts: it ends some 15 mm lower, and must still clear the board.
APPROACH = {"above": 40.0, "near": 3.0, "press": -3.0}
INWARD = 0.001                  # m towards the base: the tip slides outwards by about this as it pushes

ROBOT, WORLD = 1, 2             # contact groups: the robot touches the world, not itself
WRIST, ARM = "wrist", "arm"     # cameras
# In physics the fingertips need a little more room above the table than PHOTO_POSES leaves them
PHYSICS_POSES = {**{k: v for k, v in PHOTO_POSES.items() if not k.startswith("bench")},
                 "overview": {"joints": [0.0, -0.068, -0.091, 0.0, -1.267, 0.0]},       # as saved on the real arm
                 "at_a": {"joints": [0.0, -0.447, -0.044, 0.0, -1.08, 0.0]}}


def build_model(objects: list[dict], wrist: sc.Wrist = sc.PHOTO_WRIST) -> mujoco.MjModel:
    """The K1 on a table with the blocks and tape marks of a k1_agent.sim.scene spec."""
    unsupported = {o["kind"] for o in objects} - {"block", "mark", "sophia", "stylus"}
    if unsupported:
        raise ValueError(f"the physics simulator has no {', '.join(sorted(unsupported))} yet; "
                         "use the simple one for this scene (--physics simple)")
    with open(os.path.join(DESCRIPTION, "urdf", "k1_standalone.urdf"), encoding="utf-8") as f:
        urdf = re.sub(r'filename="[^"]*?([^/"]+\.STL)"', r'filename="\1"', f.read())
    urdf = re.sub(r"(<robot[^>]*>)", r'\1<mujoco><compiler balanceinertia="true" discardvisual="false"/></mujoco>',
                  urdf, count=1)
    meshes = {}
    for path in glob.glob(os.path.join(DESCRIPTION, "meshes", "*.STL")):
        with open(path, "rb") as f:
            meshes[os.path.basename(path)] = f.read()
    spec = mujoco.MjSpec.from_string(urdf, assets=meshes)
    spec.option.timestep = TIMESTEP
    spec.option.integrator = mujoco.mjtIntegrator.mjINT_IMPLICITFAST
    spec.option.cone = mujoco.mjtCone.mjCONE_ELLIPTIC
    spec.option.impratio = 10.0                 # firmer friction, so a held block doesn't creep
    spec.option.noslip_iterations = 5           # nor the joints, whose friction would otherwise give slowly
    spec.stat.extent, spec.stat.center = 1.0, [0.2, 0.0, 0.2]
    spec.visual.map.znear = 0.005
    spec.visual.headlight.ambient, spec.visual.headlight.diffuse = [0.45] * 3, [0.35] * 3
    spec.visual.headlight.specular = [0.0] * 3

    # the URDF's meshes: the moving links' convex hulls touch the world, the gripper gets boxes that fit it better
    for body in spec.bodies:
        geoms = list(body.geoms)
        gripper = body.name in ("link6", "link_gripper_left", "link_gripper_right")
        for geom in geoms:
            visual = geom.contype == 0 and geom.conaffinity == 0
            if not visual and (gripper or body.name in ("world", "base_link", "link1")):
                spec.delete(geom)
            elif visual:
                geom.rgba = [0.1, 0.1, 0.11, 1.0] if gripper else [0.32, 0.33, 0.36, 1.0]
            else:
                geom.contype, geom.conaffinity, geom.group = ROBOT, 0, 3

    def solid(body, low, high):
        body.add_geom(type=mujoco.mjtGeom.mjGEOM_BOX, pos=[(a + b) / 2 for a, b in zip(low, high)],
                      size=[(b - a) / 2 for a, b in zip(low, high)], contype=ROBOT, conaffinity=0, group=3,
                      friction=FRICTION, condim=4, solref=HARD, mass=0.0)

    link6 = spec.body("link6")
    solid(link6, (0.0, -0.058, -0.0223), (0.045, 0.058, 0.0359))
    solid(link6, (0.045, -0.055, -0.0075), (0.077, 0.055, 0.0075))
    solid(spec.body("link_gripper_left"), (0.008, 0.0, -0.0136), (wrist.finger_length, 0.009, 0.0136))
    solid(spec.body("link_gripper_right"), (0.008, -0.009, -0.0136), (wrist.finger_length, 0.0, 0.0136))

    if any(o["kind"] == "stylus" for o in objects):
        def rod(start, end, radius, color, **extra):
            link6.add_geom(type=mujoco.mjtGeom.mjGEOM_CAPSULE, fromto=[start, 0, 0, end, 0, 0], size=[radius, 0, 0],
                           rgba=color, contype=ROBOT, conaffinity=0, friction=FRICTION, condim=4, mass=0.002, **extra)
        rod(0.085, 0.130, STYLUS_RADIUS, [0.9, 0.9, 0.88, 1], name="stylus/shaft")
        rod(0.130, STYLUS_TIP - STYLUS_TIP_RADIUS, STYLUS_TIP_RADIUS, [0.95, 0.45, 0.1, 1], name="stylus/tip")

    # the wrist camera: MuJoCo's cameras look along -z with y up, the URDF's along z with y down
    pose = sc.Pose(sc.rpy(*sc.CAMERA_RPY)) * sc.Pose(sc.axis_angle((1, 0, 0), -wrist.camera_tilt))
    quat = np.zeros(4)
    mujoco.mju_mat2Quat(quat, (np.array(pose.r) @ np.diag([1.0, -1.0, -1.0])).flatten())
    link6.add_camera(name=WRIST, pos=wrist.camera_offset, quat=quat,
                     fovy=math.degrees(2 * math.atan(sc.HEIGHT / 2 / wrist.focal)))

    for name, (stiffness, damping, friction, limit) in zip(JOINTS, MOTORS):
        joint = spec.joint(name)
        joint.armature, joint.frictionloss = ARMATURE, friction
        motor = spec.add_actuator(name=name, target=name, trntype=mujoco.mjtTrn.mjTRN_JOINT, group=1)
        motor.set_to_position(kp=stiffness, kv=damping)
        motor.forcelimited, motor.forcerange = True, [-limit, limit]
    for name in FINGERS:
        joint = spec.joint(name)
        joint.armature = 0.05
        motor = spec.add_actuator(name=name, target=name, trntype=mujoco.mjtTrn.mjTRN_JOINT, group=1)
        motor.set_to_position(kp=2000.0, kv=40.0)
        motor.forcelimited, motor.forcerange = True, [-GRIP_FORCE, GRIP_FORCE]

    world = spec.worldbody
    wood = [c / 255 for c in sc.TABLE]
    spec.add_texture(name="grid", type=mujoco.mjtTexture.mjTEXTURE_2D, builtin=mujoco.mjtBuiltin.mjBUILTIN_FLAT,
                     mark=mujoco.mjtMark.mjMARK_EDGE, rgb1=wood, rgb2=wood, markrgb=[c * 0.88 for c in wood],
                     width=128, height=128)
    grid = spec.add_material(name="grid", texrepeat=[20, 20], texuniform=True, specular=0.0)
    grid.textures[mujoco.mjtTextureRole.mjTEXROLE_RGB] = "grid"
    spec.add_texture(name="sky", type=mujoco.mjtTexture.mjTEXTURE_SKYBOX, builtin=mujoco.mjtBuiltin.mjBUILTIN_FLAT,
                     rgb1=[c / 255 for c in sc.WALL], rgb2=[c / 255 for c in sc.WALL], width=32, height=32)
    world.add_geom(name="table", type=mujoco.mjtGeom.mjGEOM_BOX, pos=[0.4, 0.0, -0.02], size=[0.8, 1.0, 0.02],
                   material="grid", contype=WORLD, conaffinity=ROBOT | WORLD, friction=FRICTION, condim=4)
    world.add_light(pos=[0.1, 0.4, 1.2], dir=[0.1, -0.3, -1.0], type=mujoco.mjtLightType.mjLIGHT_DIRECTIONAL,
                    diffuse=[0.4] * 3, specular=[0.0] * 3, castshadow=True)
    eye, target = np.array([0.62, -0.62, 0.46]), np.array([0.17, 0.0, 0.13])
    back = (eye - target) / np.linalg.norm(eye - target)
    right = np.cross([0.0, 0.0, 1.0], back)
    right /= np.linalg.norm(right)
    world.add_camera(name=ARM, pos=eye, xyaxes=[*right, *np.cross(back, right)], fovy=42.0)

    for obj in objects:
        rgba = [c / 255 for c in sc.COLORS.get(obj.get("color"), sc.COLORS["red"])] + [1.0]
        x, y, z = obj["xyz"]
        if obj["kind"] == "stylus":
            continue
        if obj["kind"] == "sophia":
            sophia.add_to(spec, obj, contype=WORLD, conaffinity=ROBOT | WORLD, friction=FRICTION, condim=4, solref=HARD)
            continue
        if obj["kind"] == "mark":
            for size in ([0.025, 0.004, 0.0004], [0.004, 0.025, 0.0004]):
                world.add_geom(type=mujoco.mjtGeom.mjGEOM_BOX, pos=[x, y, z + 0.0004], size=size, rgba=rgba,
                               contype=0, conaffinity=0)
            continue
        size = [v / 2 for v in obj["size"]]
        body = world.add_body(name=obj["name"], pos=[x, y, z + size[2]])
        body.add_freejoint()
        body.add_geom(type=mujoco.mjtGeom.mjGEOM_BOX, size=size, rgba=rgba, density=BLOCK_DENSITY, friction=FRICTION,
                      condim=4, solref=HARD, contype=WORLD, conaffinity=ROBOT | WORLD)
    return spec.compile()


def aim(model: mujoco.MjModel, point, reach: float = STYLUS_TIP, roll: float = 0.0) -> list[float]:
    """The joints that put the point `reach` ahead of link6 (default: the stylus's tip) at `point` (arm frame, m),
    with the gripper pointing straight down."""
    data, link6 = mujoco.MjData(model), model.body("link6").id
    q, dofs = [model.joint(n).qposadr[0] for n in JOINTS], [model.joint(n).dofadr[0] for n in JOINTS]
    data.qpos[q] = PHYSICS_POSES["overview"]["joints"]
    down, moves, turns = np.array([0.0, 0.0, -1.0]), np.zeros((3, model.nv)), np.zeros((3, model.nv))
    for _ in range(200):
        mujoco.mj_kinematics(model, data)
        mujoco.mj_comPos(model, data)
        axis = data.xmat[link6].reshape(3, 3)[:, 0]
        tip = data.xpos[link6] + reach * axis
        error = np.concatenate([point - tip, 0.3 * np.cross(axis, down)])
        if np.abs(error).max() < 1e-5:
            break
        mujoco.mj_jac(model, data, moves, turns, tip, link6)
        jacobian = np.vstack([moves, 0.3 * turns])[:, dofs]
        jacobian[:, [3, 5]] = 0.0                       # the two rolls stay at 0
        data.qpos[q] += jacobian.T @ np.linalg.solve(jacobian @ jacobian.T + 1e-5 * np.eye(6), error)
    joints = [*data.qpos[q].tolist()[:5], roll]
    if np.abs(error).max() > 1e-4 or any(not low <= p <= high for p, low, high in zip(joints, *SIM_LIMITS)):
        raise ValueError(f"the gripper can't reach {[round(float(v), 3) for v in point]} pointing straight down")
    return joints


def sophia_poses(model: mujoco.MjModel, board: dict, buttons=("rst", "fpga_rst", "sw1")) -> dict:
    """Poses above, near and on the board's buttons, calculated from where it really is: as if taught by hand."""
    poses = {k: v for k, v in PHYSICS_POSES.items() if k in ("zero", "home", "ready", "overview")}
    for name in buttons:
        for pose, height in APPROACH.items():
            x, y, z = sophia.to_world(board, *sophia.BUTTONS[name], sophia.BUTTON_TOP + height)
            inward = 1 - INWARD / math.hypot(x, y)
            joints = aim(model, [x * inward, y * inward, z])
            poses[f"{pose}_{name}"] = {"joints": [round(p, 4) for p in joints], "gripper": 0.0}
    return poses


class World:
    """The model and its state, with the motors' behaviour, but no clock and no server: `PhysicsSim` runs one in real
    time, k1_agent.lab.trials as fast as it can."""

    CHANGED = ("body_pos", "body_quat", "qpos0", "geom_pos", "light_diffuse", "actuator_gainprm", "actuator_biasprm")

    def __init__(self, objects: list[dict], wrist: sc.Wrist = sc.PHOTO_WRIST):
        self.objects = objects
        self.model = model = build_model(objects, wrist)
        self.data = mujoco.MjData(model)
        board = next((o for o in objects if o["kind"] == "sophia"), None)
        self.board = sophia.SophiaLake(model, board.get("program")) if board else None
        self.holds_stylus = any(o["kind"] == "stylus" for o in objects)
        # where the fingers stop: on the stylus, if there is one
        self._closed = STYLUS_RADIUS - sc.FINGER_BASE[1] if self.holds_stylus else -FINGER_TRAVEL_M
        self.q = [model.joint(n).qposadr[0] for n in JOINTS]
        self.fingers = [model.joint(n).qposadr[0] for n in FINGERS]
        self._dofs = [model.joint(n).dofadr[0] for n in JOINTS]
        self._original = {name: getattr(model, name).copy() for name in self.CHANGED}
        self._headlight = model.vis.headlight.ambient.copy(), model.vis.headlight.diffuse.copy()
        self.change({})
        self.place([0.0] * 6, 1.0)

    def subject(self) -> dict | None:
        """What an experiment moves around: the board, or else the first block."""
        return next((o for o in self.objects if o["kind"] in ("sophia", "block")), None)

    def change(self, change: dict):
        """Make the world differ from the ideal one, for an experiment's trial. Everything not named is as built.
        x, y (m) and yaw (rad): where the subject is; second, third: the same for the other blocks, [x, y, yaw]; light, motors, friction: factors on the brightness, the
        motors' stiffness and their friction; lying: {block: [x, y, z, quaternion]}, where blocks were left, instead of the above; stylus: [y, z], how far its tip is off centre (m); faults: what is wrong
        with the board (sophia.FAULTS), chip: what the chip did before (sophia.SophiaLake.history), both from the next place()."""
        model = self.model
        for name, value in self._original.items():
            getattr(model, name)[:] = value
        x, y, yaw = change.get("x", 0.0), change.get("y", 0.0), change.get("yaw", 0.0)
        subject = self.subject()
        self.moved = subject and {**subject, "yaw": subject.get("yaw", 0.0) + yaw,
                                  "xyz": [subject["xyz"][0] + x, subject["xyz"][1] + y, subject["xyz"][2]]}
        if subject and subject["kind"] == "sophia":
            body, turn = model.body("sophia").id, self.moved["yaw"] - math.pi / 2
            model.body_pos[body] = sophia.to_world(self.moved, 0, 0)
            model.body_quat[body] = [math.cos(turn / 2), 0, 0, math.sin(turn / 2)]
        elif subject:
            start = model.jnt_qposadr[model.body(subject["name"]).jntadr[0]]
            model.qpos0[start:start + 2] = self.moved["xyz"][:2]
            model.qpos0[start + 3:start + 7] = [math.cos(self.moved["yaw"] / 2), 0, 0, math.sin(self.moved["yaw"] / 2)]
        self.moved_blocks = {}                  # the other blocks, where they are now
        for block, key in zip([o for o in self.objects if o["kind"] == "block"][1:], ("second", "third")):
            x, y, yaw = change.get(key, (0.0, 0.0, 0.0))
            start = model.jnt_qposadr[model.body(block["name"]).jntadr[0]]
            now = {**block, "yaw": block.get("yaw", 0.0) + yaw, "xyz": [block["xyz"][0] + x, block["xyz"][1] + y, block["xyz"][2]]}
            self.moved_blocks[block["name"]] = now
            model.qpos0[start:start + 2] = now["xyz"][:2]
            model.qpos0[start + 3:start + 7] = [math.cos(now["yaw"] / 2), 0, 0, math.sin(now["yaw"] / 2)]
        for name, pose in change.get("lying", {}).items():
            start = model.jnt_qposadr[model.body(name).jntadr[0]]
            model.qpos0[start:start + 7] = pose
        light, motors = change.get("light", 1.0), change.get("motors", 1.0)
        model.light_diffuse[:] = self._original["light_diffuse"] * light
        model.vis.headlight.ambient[:], model.vis.headlight.diffuse[:] = [v * light for v in self._headlight]
        model.actuator_gainprm[:6, 0] *= motors
        model.actuator_biasprm[:6, 1] *= motors
        if self.board is not None:
            self.board.faults = tuple(change.get("faults", ()))
            self.board.history = change.get("chip")
        self._friction = [m[2] * change.get("friction", 1.0) for m in MOTORS]
        if self.holds_stylus:
            for name in ("stylus/shaft", "stylus/tip"):
                model.geom_pos[model.geom(name).id, 1:] += change.get("stylus", (0.0, 0.0))

    def place(self, joints, gripper: float):
        """Everything back to its start, the arm at `joints`."""
        mujoco.mj_resetData(self.model, self.data)
        if self.board is not None:
            self.board.reset()
        self.gripper = gripper
        self._finger_target = self._finger_goal()
        self.data.qpos[self.q] = joints
        self.data.qpos[self.fingers] = self._finger_target
        self.target = list(joints)
        self.power(True)
        mujoco.mj_forward(self.model, self.data)

    def power(self, on: bool):
        self.powered = on
        self.model.opt.disableactuator = 0 if on else 1 << 1        # actuator group 1: all of them
        self.model.dof_frictionloss[self._dofs] = self._friction if on else [RELEASED_FRICTION] * 6

    def joints(self) -> list[float]:
        return self.data.qpos[self.q].tolist()

    def _finger_goal(self) -> float:
        return self._closed if self.holds_stylus else -FINGER_TRAVEL_M * (1.0 - self.gripper)

    def touches_gripper(self, name: str) -> bool:
        """Is the arm in contact with that block?"""
        block, arm = self.model.body(name).id, self.model.body("link1").id
        for i in range(self.data.ncon):
            bodies = {int(self.model.geom_bodyid[g]) for g in self.data.contact[i].geom}
            if block in bodies and any(self.model.body_rootid[b] == self.model.body_rootid[arm] for b in bodies - {block}):
                return True
        return False

    def step(self):
        goal, step = self._finger_goal(), FINGER_SPEED * TIMESTEP
        self._finger_target += min(max(goal - self._finger_target, -step), step)
        self.data.ctrl[:6] = self.target
        self.data.ctrl[6:8] = self._finger_target
        mujoco.mj_step(self.model, self.data)
        if self.board is not None:
            self.board.step(self.data)


class PhysicsSim(SimServer):
    """SimServer with MuJoCo behind it. `scene` may hold blocks and marks (the presets "tabletop" and "empty"), or the
    Sophia Lake and a stylus ("sophia"), whose default poses are above and on its buttons."""

    def __init__(self, scene="tabletop", wrist: sc.Wrist = sc.PHOTO_WRIST, poses: dict | None = None,
                 max_velocity: float = 0.5, **kwargs):
        if poses is None:
            objects = sc.Scene.from_spec(scene).objects
            board = next((o for o in objects if o["kind"] == "sophia"), None)
            stylus = any(o["kind"] == "stylus" for o in objects)
            poses = sophia_poses(build_model(objects, wrist), board) if board and stylus else PHYSICS_POSES
        super().__init__(scene=scene, wrist=wrist, poses=poses, max_velocity=max_velocity, **kwargs)
        self._images: dict = {}                 # camera -> (time it was asked for, number, jpeg)
        self._wanted: set = set()
        self._image_ready = threading.Condition()
        self._render_error: Exception | None = None
        self._reset_lock = threading.Lock()
        self.resets = 0                         # so that a program can tell that the scene started over
        self._resetting = False                 # the arm holds still and ignores the controller
        self._script = None                     # a recorded sequence that drives the arm instead (see play)
        self._load(scene)
        self._add_console()
        if self.page:
            self._add_arm_view()
            self._add_board_status()

    def _load(self, scene):
        world = World(sc.Scene.from_spec(scene).objects, self.wrist)
        with self._lock:
            self.world, self._loaded = world, scene
            self.arm, self.gripper = world.joints(), world.gripper

    # what tests and tools look at
    model = property(lambda self: self.world.model)
    data = property(lambda self: self.world.data)
    board = property(lambda self: self.world.board)

    def switch_scene(self, scene: str):
        """Another scene, with the poses that belong to it, on the running server."""
        objects = sc.Scene.from_spec(scene).objects
        board = next((o for o in objects if o["kind"] == "sophia"), None)
        poses = sophia_poses(build_model(objects, self.wrist), board) if board else PHYSICS_POSES
        self.poses.replace({name: {"gripper": None, **pose} for name, pose in poses.items()})
        self.start_pose = poses["overview"]["joints"]
        self.reset(self.start_pose, scene=scene)

    def play(self, script) -> bool:
        """Let `script` (experiments.Script) drive the arm, in step with the physics so that a replay repeats the
        trial. Returns True when it finished, False if anyone pressed STOP or moved the arm."""
        with self._lock:
            self._script, self._script_steps, seq = script, 0, self.controller.goal_seq
        while not script.done and self._running and self.controller.goal_seq == seq and self.controller.enabled:
            time.sleep(0.05)
        with self._lock:
            self._script = None
            self.controller.stop()
            self.controller.set_enabled(False)          # it takes over again from where the arm is
            self.controller.set_enabled(True)
            self.world.power(True)
        return script.done

    # ---- what the evaluations' simulator does with geometry, done with physics ----

    def start(self):
        self._running = True
        threading.Thread(target=self._render_loop, daemon=True).start()
        return super().start()

    def reset(self, joints=None, gripper: float = 1.0, enabled: bool = True, scene=None, change: dict | None = None):
        """As SimServer.reset; `change` makes the world differ from the ideal one (see World.change)."""
        if scene is not None and scene != self._loaded:
            self._load(scene)
        with self._reset_lock:
            with self._lock:
                self.resets += 1
                self._resetting = True          # or a move that was under way would pull the arm back
                self.world.change(change or {})
                self.world.place(list(joints if joints is not None else [0.0] * 6), gripper)
                self.arm, self.gripper = self.world.joints(), gripper
                self._clear_faults()
            time.sleep(0.1)                     # a joint state from the new pose reaches the controller
            self.controller.set_enabled(False)
            self.controller.set_enabled(enabled)
            with self._lock:
                self._resetting = False
            deadline = time.monotonic() + 2
            while enabled and self.controller.not_ready_reason() is not None and time.monotonic() < deadline:
                time.sleep(0.02)

    def _loop(self):
        clock = time.monotonic()
        next_command = next_report = clock
        while self._running:
            now = time.monotonic()
            if now >= next_command:
                next_command = max(next_command + COMMAND_PERIOD, now)
                with self._lock:
                    if not self._resetting and self._script is None:
                        self._command()
            clock = max(clock, now - MAX_CATCH_UP)
            with self._lock:
                while clock < now:
                    self._step()
                    clock += TIMESTEP
                measured, stale = self._measured(), now < self._stale_until
            if now >= next_report:
                next_report = max(next_report + REPORT_PERIOD, now)
                if not stale:
                    self.controller.on_joint_state(ARM_JOINTS + ["gripper"], measured)
            time.sleep(0.005)

    def _command(self):
        enabled = self.controller.enabled
        arm, gripper = self.controller.tick(COMMAND_PERIOD)
        if enabled != self.world.powered:
            self.world.power(enabled)
            self.world.target = self.world.joints()             # no jump when the motors come back
        if arm is not None:
            self.world.target = arm
        if gripper is not None:
            self.gripper = self.world.gripper = gripper

    def _step(self):
        if self._script is not None and not self._script.done:
            if self._script_steps % COMMAND_STEPS == 0:
                self.world.target, self.world.gripper = self._script.tick()
                self.gripper = self.world.gripper
            self._script_steps += 1
        self.world.step()
        self.arm = self.world.joints()

    def _opening(self) -> float:
        return min(max(1.0 + float(np.mean(self.data.qpos[self.world.fingers])) / FINGER_TRAVEL_M, 0.0), 1.0)

    def position(self, name: str) -> list[float]:
        """Where a block's centre is, in metres."""
        with self._lock:
            return self.data.body(name).xpos.tolist()

    def lying(self) -> dict:
        """Where every block is now, for `change` to put them back there."""
        with self._lock:
            starts = {o["name"]: self.model.jnt_qposadr[self.model.body(o["name"]).jntadr[0]] for o in self.world.objects if o["kind"] == "block"}
            return {name: self.data.qpos[start:start + 7].tolist() for name, start in starts.items()}

    def board_status(self) -> dict:
        """What the Sophia Lake has noticed: presses, forces, LEDs (see sophia.SophiaLake.status)."""
        with self._lock:
            return self.board.status() if self.board is not None else {}

    def read_serial(self, port: str, after: int = 0) -> list[tuple[int, float, str]]:
        """What the Sophia Lake printed on a serial port since line number `after` (see sophia.SophiaLake.read_serial)."""
        with self._lock:
            return self.board.read_serial(port, after) if self.board is not None else []

    def load_program(self) -> str | None:
        """Load the chip's program again, as a debugger would (see sophia.SophiaLake.load_program)."""
        with self._lock:
            return self.board.load_program(self.data.time) if self.board is not None else "there is no board here"

    def experiment(self) -> dict | None:
        """How far the frozen-chip experiment is (see sophia.SophiaLake.experiment); None in other scenes."""
        with self._lock:
            return self.board.experiment(self.data.time) if self.board is not None else None

    def start_experiment(self):
        """Start the frozen-chip experiment, from the beginning if it already ran."""
        if self.experiment()["phase"] != "ready":
            self.reset(self.start_pose)
            self.controller.set_gripper(1.0)
        with self._lock:
            self.board.start(self.data.time)

    def give_up(self, why: str):
        with self._lock:
            if self.board is not None:
                self.board.give_up(why, self.data.time)

    def _unsupported(self, *args, **kwargs):
        raise NotImplementedError("this fault only exists in the simple simulator (k1_agent.sim.server)")

    block = stall_gripper = set_zero_shift = drop_held = view = _unsupported

    # ---- cameras: one thread owns the OpenGL context and draws what was asked for ----

    def frame(self) -> tuple[int, bytes | None]:
        if not self._camera_on:
            return 0, None
        return self.image(WRIST)

    def image(self, camera: str, max_age: float = 0.12) -> tuple[int, bytes | None]:
        """The latest picture. A video keeps asking, so it never waits; after a pause this waits for a new one."""
        now = time.monotonic()
        with self._image_ready:
            self._wanted.add(camera)
            self._image_ready.notify_all()
            self._image_ready.wait_for(lambda: self._render_error or now - self._taken(camera) <= max_age, timeout=3.0)
            if self._render_error:
                raise RuntimeError("the simulator can't draw its cameras") from self._render_error
            _, number, jpeg = self._images.get(camera, (0, 0, None))
            return number, jpeg

    def _taken(self, camera: str) -> float:
        return self._images.get(camera, (-math.inf,))[0]

    def _render_loop(self):
        from PIL import Image

        model = renderer = data = None
        try:
            while self._running:
                with self._image_ready:
                    if not self._image_ready.wait_for(lambda: self._wanted, timeout=0.5):
                        continue
                    wanted, self._wanted = self._wanted, set()
                with self._lock:
                    if model is not self.model:
                        if renderer is not None:
                            renderer.close()
                        model, data = self.model, mujoco.MjData(self.model)
                        renderer = mujoco.Renderer(model, sc.HEIGHT, sc.WIDTH)
                    data.qpos[:] = self.data.qpos
                    data.mocap_pos[:], data.mocap_quat[:] = self.data.mocap_pos, self.data.mocap_quat     # the board
                    taken = time.monotonic()
                mujoco.mj_kinematics(model, data)
                mujoco.mj_camlight(model, data)
                for camera in wanted:
                    renderer.update_scene(data, camera)
                    out = io.BytesIO()
                    Image.fromarray(renderer.render()).save(out, format="JPEG", quality=80)
                    with self._image_ready:
                        number = self._images.get(camera, (0, 0, None))[1] + 1
                        self._images[camera] = (taken, number, out.getvalue())
                        self._image_ready.notify_all()
        except Exception as e:
            with self._image_ready:
                self._render_error = e
                self._image_ready.notify_all()
            raise
        finally:
            if renderer is not None:
                renderer.close()

    def _add_board_status(self):
        @self.app.get("/sim/board")
        def board():
            return self.board_status()

        self.add_to_page("""<div id="sim-board-card" hidden>
<p class="muted">board (simulator only; the AI does not see this)</p>
<pre id="sim-board" style="white-space:pre-wrap"></pre></div>
<script>
setInterval(async () => {
  const b = await (await fetch('/sim/board')).json();
  document.getElementById('sim-board-card').hidden = !b.presses;
  if (!b.presses) return;
  const pressed = Object.entries(b.presses).filter(([, n]) => n).map(([k, n]) => `${k} x${n}`);
  document.getElementById('sim-board').textContent = `chip: ${b.chip}\\nLEDs on: ${b.lit.join(', ') || 'none'}\\n` +
    `pressed: ${pressed.join(', ') || 'nothing yet'}\\nbumped into other parts: ${b.bumps}\\n` +
    `chip's console: ${b.console.join(' | ') || 'nothing'}\\n` +
    b.log.map(([t, what]) => `${t.toFixed(1)} s  ${what}`).join('\\n');
}, 500);
</script>""")

    def _add_console(self):
        """What the dev board prints, for the agent's read_console. The real board needs a small server like this one."""
        from fastapi import Header, HTTPException

        @self.app.get("/console")
        def console(lines: int = 60, authorization: str = Header("")):
            if not secrets.compare_digest(authorization, f"Bearer {self.token}"):
                raise HTTPException(status_code=401)
            if self.board is None:
                raise HTTPException(status_code=404, detail="there is no board here")
            found = sorted((number, at, port, text) for port in ("soc", "fpga") for number, at, text in self.read_serial(port))
            return {"lines": [{"port": port, "time": at, "text": text} for _, at, port, text in found[-max(1, lines):]]}

        def signed_in(authorization: str):
            if not secrets.compare_digest(authorization, f"Bearer {self.token}"):
                raise HTTPException(status_code=401)
            if self.board is None or self.board.program is None:
                raise HTTPException(status_code=404, detail="no program can be loaded here")

        @self.app.get("/program")
        def loader(authorization: str = Header("")):
            signed_in(authorization)
            return {"ok": True}

        @self.app.post("/program")
        def load(authorization: str = Header("")):
            signed_in(authorization)
            problem = self.load_program()
            return {"ok": problem is None, "message": problem or "loaded and started"}

    def _add_arm_view(self):
        from fastapi.responses import StreamingResponse

        async def frames():
            while self._running:
                jpeg = (await asyncio.to_thread(self.image, ARM, 0.3))[1]     # it may wait; the server must not
                if jpeg is not None:            # the first picture can take a while
                    yield b"--k1frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"
                await asyncio.sleep(0.1)

        @self.app.get("/arm.mjpeg")             # open to anyone on this computer: it only shows a simulated arm
        async def arm_view():
            return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=k1frame",
                                     headers={"Cache-Control": "no-store"})

        self.add_to_page('<p class="muted">whole arm (simulator only; the AI does not see this)</p>\n'
                         '<img src="/arm.mjpeg" alt="the whole simulated arm" style="width:100%;border-radius:6px">')
