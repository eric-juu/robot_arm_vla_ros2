"""
Practice with a block that needs nobody to reset it and no AI: find the block with the camera, pick it up, check that it
is really held, put it down somewhere new, check that, and start over (BlockPractice).

A block has no log to report what happened, unlike the dev board (k1_agent.bench). Two witnesses replace it, and only
if both agree the answer is "worked" or "failed"; otherwise it is "can't tell", which never counts as success:

    the fingers    closed on nothing they meet; on a block they stop early
    the camera     a held block stays at the same place in the picture while the arm moves; one on the table doesn't,
                   and looks exactly as large as a block on the table should

It uses what the real arm reports too (joints, finger position, camera). The camera's place on the wrist
(scene.PHOTO_WRIST) is an estimate from photos and has to be measured on the real arm first.
"""
import io
import math
import random
import time

import numpy as np

from k1_agent import vision
from k1_agent.bench import FAILED, UNKNOWN, WORKED
from k1_agent.sim import scene as sc

WRIST = sc.PHOTO_WRIST
SIZE = 0.030                            # the block's edges, m
# heights of the grip point over the table, m. The fingertips are 20 mm lower: closer, they push on the table and the arm
# drags the block along. It is held a little low, so RELEASE lets it drop a few millimetres
ABOVE, AT, RELEASE = 0.075, 0.022, 0.027
FURTHER_BACK = (0.235, 0.0, 0.10)       # the grip point for a second look, if the gripper hides part of the block
EMPTY = -0.031                          # fingers further closed than this (m, -0.034 is shut) hold nothing
SAME_PLACE = 8.0                        # pixels a held block may shift in the picture between two arm poses
FIT = 3.0                               # pixels by which a block on the table may differ from its expected outline
ON_SPOT = 0.012                         # how far from the intended spot a block may end up, m
REACH_X, REACH_Y = (0.255, 0.325), (-0.055, 0.055)      # where it is put down: well in view from overview, and in reach
CLEAR = 0.078                           # this far from anything else on the table, so that the fingers have room
GIVE_UP = 3                             # rounds in a row that didn't work before it asks for a person
SETTLE = 0.6                            # s until the arm has really stopped
STACK_VIEWS, VIEW_HEIGHT = (0.0, -0.035), 0.15     # grip points this far beyond a stack, to look at it from two places, m
AGREE = 0.004                           # how far apart the two views may place the same block, m
NEAR, MOST_NUDGES, MOST_AIM_OFF = 0.003, 5, 0.15       # m from the goal that is good enough; tries; rad
USED = (0, 1, 2, 4)                     # the joints that place the gripper; wrist_roll stays 0, gripper_roll turns it
MARGIN, PURE = 80, 1.6                  # pixels to look around a blob; how much stronger its colour is than the other two
DIRECTIONS = np.array([[math.cos(a), math.sin(a)] for a in np.arange(24) * math.pi / 12])


def reach(start, point, roll: float = 0.0) -> list[float] | None:
    """The joints that hold the grip point at `point` (m, arm frame) with the gripper straight down, or None."""
    joints = [*start[:3], 0.0, start[4], roll]

    def error(q):
        link6 = sc.forward(q, WRIST)["link6"]
        tip, axis = link6.point(WRIST.grasp_offset), [row[0] for row in link6.r]
        flat = math.hypot(tip[0] - 0.045, tip[1]) or 1.0
        lean = (axis[0] * (tip[0] - 0.045) + axis[1] * tip[1]) / flat
        return np.array([*(p - t for p, t in zip(point, tip)), -0.1 * lean])
    for _ in range(40):
        e = error(joints)
        if np.abs(e).max() < 1e-5:
            down = sc.forward(joints, WRIST)["link6"].r[2][0] < -0.99
            return joints if down else None
        columns = []
        for j in USED:
            moved = joints[:]
            moved[j] += 1e-5
            columns.append((error(moved) - e) / 1e-5)
        step = np.linalg.lstsq(np.array(columns).T, -e, rcond=1e-6)[0]
        for j, d in zip(USED, step):
            joints[j] += float(np.clip(d, -0.3, 0.3))
    return None


def outline(joints, x: float, y: float, yaw: float, base: float = 0.0) -> np.ndarray:
    """How far a block standing at height `base` (the table: 0) reaches in the picture in each of DIRECTIONS, in pixels."""
    camera, half = sc.forward(joints, WRIST)["camera"], SIZE / 2
    c, s = math.cos(yaw), math.sin(yaw)
    corners = np.array([[x + c * a - s * b, y + s * a + c * b, z] for a in (-half, half) for b in (-half, half) for z in (base, base + SIZE)])
    local = (corners - np.array(camera.t)) @ np.array(camera.r)
    pixels = local[:, :2] / np.maximum(local[:, 2:], 1e-3) * WRIST.focal + [sc.WIDTH / 2, sc.HEIGHT / 2]
    return (pixels @ DIRECTIONS.T).max(axis=0)


def _connected(mask: np.ndarray, box: tuple) -> np.ndarray:
    """The part of the mask that hangs together with what is in the box; compression leaves stray pixels elsewhere."""
    part, size = np.zeros_like(mask), 0
    part[box[0]:box[1], box[2]:box[3]] = mask[box[0]:box[1], box[2]:box[3]]
    while part.sum() > size:
        size = part.sum()
        grown = part.copy()
        grown[1:] |= part[:-1]
        grown[:-1] |= part[1:]
        grown[:, 1:] |= part[:, :-1]
        grown[:, :-1] |= part[:, 1:]
        part = grown & mask
    return part


def locate(jpeg: bytes, joints, color: str = "red", base: float = 0.0) -> dict:
    """The largest blob of that colour, read as a block on the table, or standing at height `base`: {"seen": bool, "pixel": [u, v], "x", "y", "yaw",
    "off": how badly it fits such a block, in pixels}. A held block, or half a block, fits badly."""
    from PIL import Image

    blobs = vision.find_color(jpeg, color, 300)
    if not blobs:
        return {"seen": False}
    blob = blobs[0]
    left, top = max(blob["left"] - MARGIN, 0), max(blob["top"] - MARGIN, 0)
    img = Image.open(io.BytesIO(jpeg)).convert("RGB")
    box = np.asarray(img.crop((left, top, min(blob["right"] + MARGIN, img.width), min(blob["bottom"] + MARGIN, img.height)))).astype(float)
    # find_color misses the shaded sides in dim light, so the outline is taken by the colours' proportions
    strong = {"red": 0, "green": 1, "blue": 2}[color]
    pure = (box[..., strong] > PURE * np.delete(box, strong, axis=2).max(axis=2)) & (box[..., strong] > 30)
    v, u = np.nonzero(_connected(pure, (blob["top"] - top, blob["bottom"] - top + 1, blob["left"] - left, blob["right"] - left + 1)))
    if len(u) < 300:
        return {"seen": False}
    measured = (np.stack([u + left + 0.5, v + top + 0.5], 1) @ DIRECTIONS.T).max(axis=0) + 0.5     # to the pixels' far edge
    camera, middle = sc.forward(joints, WRIST)["camera"], [float(u.mean()) + left, float(v.mean()) + top]
    ray = np.array(camera.r) @ [(middle[0] - sc.WIDTH / 2) / WRIST.focal, (middle[1] - sc.HEIGHT / 2) / WRIST.focal, 1.0]
    result = {"seen": True, "pixel": [round(p, 1) for p in middle], "off": math.inf}
    if ray[2] > -0.05:
        return result
    middle = np.array(camera.t) + ray * ((base + SIZE / 2 - camera.t[2]) / ray[2])
    for yaw in (0.0, math.pi / 6, math.pi / 3):
        guess = np.array([middle[0], middle[1], yaw])
        for _ in range(12):
            wrong = measured - outline(joints, *guess, base)
            slopes = np.array([(outline(joints, *(guess + d), base) - outline(joints, *guess, base)) / 1e-4 for d in np.eye(3) * 1e-4]).T
            guess = guess + np.clip(np.linalg.lstsq(slopes, wrong, rcond=1e-6)[0], [-0.02, -0.02, -0.2], [0.02, 0.02, 0.2])
        off = float(np.sqrt(np.mean((measured - outline(joints, *guess, base)) ** 2)))
        if off < result["off"]:
            result.update(off=round(off, 2), x=float(guess[0]), y=float(guess[1]), yaw=float(guess[2]))
    return result


def on_table(look: dict) -> bool:
    return look["seen"] and look["off"] <= FIT


def judge_pick(fingers: float | None, first: dict, second: dict) -> dict:
    """Is the block in the gripper? `first` and `second` are locate()'s answers from two different arm poses."""
    stopped = None if fingers is None else fingers > EMPTY
    still = first["seen"] and second["seen"] and math.dist(first["pixel"], second["pixel"]) <= SAME_PLACE
    if stopped and still:
        return {"result": WORKED, "why": "the fingers stopped on it and it moves with the hand"}
    if stopped is False and on_table(second) and not still:
        return {"result": FAILED, "why": "the fingers closed on nothing and it is still on the table"}
    fingers_say = {None: "the fingers report nothing", True: "the fingers stopped on something", False: "the fingers closed on nothing"}[stopped]
    camera_says = "it moves with the hand" if still else "it is on the table" if on_table(second) else \
        "the camera doesn't show it clearly" if second["seen"] else "the camera doesn't see it"
    return {"result": UNKNOWN, "why": f"{fingers_say}, but {camera_says}"}


def judge_place(spot, look: dict) -> dict:
    """Is the block on the table where it was meant to be, seen after the arm let go and went away?"""
    if not look["seen"]:
        return {"result": UNKNOWN, "why": "the camera doesn't see it"}
    if not on_table(look):
        return {"result": UNKNOWN, "why": "it doesn't look like a block lying on the table"}
    off = math.dist(spot, (look["x"], look["y"]))
    where = f"it lies {off * 1000:.0f} mm from the spot"
    return {"result": WORKED if off <= ON_SPOT else FAILED, "why": where}


def judge_stack(first: dict, second: dict) -> dict:
    """Does the red block stand on the blue one? Each argument is a view from another place: {"high", "low"}, the red
    block read as standing one block up and as lying on the table. Two views of the same block only agree on where it is
    if the height is right, and a block that is still held moves with the hand. Nothing but the blue block is on the
    table for it to stand on."""
    fits = {}
    for name in ("high", "low"):
        a, b = first[name], second[name]
        if on_table(a) and on_table(b):
            apart = math.dist((a["x"], a["y"]), (b["x"], b["y"]))
            if apart <= AGREE:
                fits[name] = apart
    if len(fits) == 1:
        return {"result": WORKED, "why": "both views show the red block standing one block above the table"} if "high" in fits else \
            {"result": FAILED, "why": "both views show the red block lying on the table"}
    if not (first["high"]["seen"] and second["high"]["seen"]):
        return {"result": UNKNOWN, "why": "the camera doesn't see the red block clearly"}
    return {"result": UNKNOWN, "why": "the red block is neither flat on the table nor standing on the blue one"}


class BlockPractice:
    """Rounds of pick up, check, put down somewhere new, check. After a failed round it looks again and goes on; after
    GIVE_UP of them in a row, or when it can't find the block, it stops and asks for a person."""

    def __init__(self, prims, color: str = "red", others=("blue",), seed: int = 1, on_row=lambda row: None,
                 cancelled=lambda: False):
        self.prims, self.color, self.others = prims, color, others
        self.rng, self.on_row, self.cancelled = random.Random(seed), on_row, cancelled
        self.rows: list[dict] = []
        self.look: dict = {"seen": False}

    # ---- moving and looking ----

    def _see(self, color: str | None = None) -> dict:
        self.prims.wait(SETTLE)
        seen = self.prims.observe()
        self._fingers = seen["gripper_measured"]
        self._joints = list(seen["joints"].values())
        self._image = seen["image"]
        return locate(seen["image"], self._joints, color or self.color) if seen["image"] else {"seen": False}

    def _find(self) -> dict:
        """Look from overview, and once more from further back if that doesn't show a whole block."""
        self.prims.go_pose("overview")
        look = self._see()
        if not on_table(look):
            joints = reach(self._joints, FURTHER_BACK)
            if joints and self.prims.move_joints(joints)["ok"]:
                again = self._see()
                if on_table(again):
                    return again
        return look

    def _over(self, x: float, y: float, height: float, turn: float) -> bool:
        """Move the grip point there. Friction and gravity leave the arm up to 20 mm short, differently each time, so
        it measures where it is and aims off by what is missing. False if it can't get there."""
        goal = reach(self._joints, (x, y, height), turn)
        if goal is None:
            return False
        aim = goal
        for _ in range(MOST_NUDGES):
            moved = self.prims.move_joints(aim, timeout=4.0)
            if not moved["ok"] and moved.get("error") != "not_reached":
                return False
            self.prims.wait(SETTLE)
            now = list(self.prims.observe()["joints"].values())
            if math.dist(sc.forward(now, WRIST)["link6"].point(WRIST.grasp_offset), (x, y, height)) < NEAR:
                return True
            aim = [min(max(a + g - n, g - MOST_AIM_OFF), g + MOST_AIM_OFF) for a, g, n in zip(aim, goal, now)]
        return height < ABOVE                   # low down it may rest on something; the checks afterwards decide

    @staticmethod
    def _turn(x: float, y: float, yaw: float) -> float:
        """gripper_roll for a block at that angle: one of its four sides is always within 45 degrees."""
        return -((yaw - math.atan2(y, x) + math.pi / 4) % (math.pi / 2) - math.pi / 4)

    def _spot(self) -> tuple[float, float, float]:
        """A new place and angle, clear of the other things on the table."""
        taken = []
        for color in self.others:
            look = locate(self._image, self._joints, color) if self._image else {"seen": False}
            if look["seen"] and "x" in look:
                taken.append((look["x"], look["y"]))
        for _ in range(200):
            x, y = self.rng.uniform(*REACH_X), self.rng.uniform(*REACH_Y)
            if all(math.dist((x, y), other) > CLEAR for other in taken):
                return x, y, self.rng.uniform(-math.pi / 4, math.pi / 4)
        return 0.29, 0.0, 0.0

    # ---- one round ----

    def _add(self, action: str, answer: dict, **extra) -> dict:
        row = {"round": self.round, "action": action, **answer, **extra}
        self.rows.append(row)
        self.on_row(row)
        return row

    def pick(self) -> dict:
        x, y, yaw = (self.look[k] for k in ("x", "y", "yaw"))
        turn = self._turn(x, y, yaw)
        self.prims.set_gripper(1.0)
        if not self._over(x, y, ABOVE, turn) or not self._over(x, y, AT, turn):
            self.prims.go_pose("overview")
            return self._add("pick", {"result": FAILED, "why": "the arm could not get there"})
        self.prims.set_gripper(0.0, 1.5)
        self._over(x, y, ABOVE, turn)
        first = self._see()
        self.prims.go_pose("overview")
        self.look = self._see()
        return self._add("pick", judge_pick(self._fingers, first, self.look))

    def place(self) -> dict:
        x, y, yaw = self._spot()
        turn = self._turn(x, y, yaw)
        if not self._over(x, y, ABOVE, turn) or not self._over(x, y, RELEASE, turn):
            return self._add("place", {"result": FAILED, "why": "the arm could not get there"})
        self.prims.set_gripper(1.0)
        self._over(x, y, ABOVE, turn)
        self.look = self._find()
        return self._add("place", judge_place((x, y), self.look), spot=[round(x, 4), round(y, 4)])

    def _let_go(self):
        """Whatever the gripper may hold, put it down here, low, so that the camera can look for the block again."""
        self._over(0.29, 0.0, RELEASE + 0.004, 0.0)
        self.prims.set_gripper(1.0)
        self._over(0.29, 0.0, ABOVE, 0.0)
        self.look = self._find()

    def run(self, rounds: int) -> dict:
        began, bad, note, self.round = time.monotonic(), 0, "", 0
        self.prims.set_gripper(1.0)
        self.look = self._find()
        for self.round in range(1, rounds + 1):
            if self.cancelled():
                note = "stopped"
                break
            if not on_table(self.look):
                note = "the camera doesn't find a whole block on the table"
                break
            picked = self.pick()
            good = picked["result"] == WORKED and self.place()["result"] == WORKED
            if picked["result"] == UNKNOWN or self.rows[-1]["result"] == UNKNOWN:
                self._let_go()
            bad = 0 if good else bad + 1
            if bad == GIVE_UP:
                note = f"{GIVE_UP} rounds in a row didn't work"
                break
        count = {a: {r: sum(row["action"] == a and row["result"] == r for row in self.rows) for r in (WORKED, FAILED, UNKNOWN)}
                 for a in ("pick", "place")}
        clean = all(row["result"] == WORKED for row in self.rows) and self.rows
        status = "needs a person" if note and note != "stopped" else "stopped" if note else "passed" if clean else "finished with failures"
        return {"status": status, "findings": [note] if note else [], "seconds": round(time.monotonic() - began, 1),
                "rounds": self.round, "count": count, "steps": self.rows}


class StackCheck(BlockPractice):
    """Looks at the red and the blue block for a job (k1_agent.lab.coordinator): are both there to work with, and does
    the red one stand on the blue one? It only moves the arm above them and looks."""

    round = 0

    def _rise(self):
        """Straight up first, so that the arm doesn't sweep over what it may just have built."""
        self._joints = list(self.prims.observe()["joints"].values())
        x, y, z = sc.forward(self._joints, WRIST)["link6"].point(WRIST.grasp_offset)
        up = reach(self._joints, (x, y, VIEW_HEIGHT), self._joints[5]) if z < VIEW_HEIGHT else None
        if up:
            self.prims.move_joints(up, timeout=6.0)

    def _both(self) -> dict:
        """The last picture's red block, read both ways."""
        return {name: locate(self._image, self._joints, self.color, base) if self._image else {"seen": False}
                for name, base in (("high", SIZE), ("low", 0.0))}

    @staticmethod
    def _better(view: dict) -> dict:
        return min(view.values(), key=lambda look: look.get("off", math.inf))

    def look_at_stack(self) -> dict:
        self._rise()
        self.prims.go_pose("overview")
        self._see()
        rough = self._better(self._both())
        views = []
        for beyond in (STACK_VIEWS[0], *STACK_VIEWS):           # the first one is only to get it into the middle of the picture
            if "x" not in rough:
                return {"result": UNKNOWN, "why": "the camera doesn't see the red block"}
            far = math.hypot(rough["x"], rough["y"])
            joints = reach(self._joints, (*(v * (far + beyond) / far for v in (rough["x"], rough["y"])), VIEW_HEIGHT))
            moved = self.prims.move_joints(joints, timeout=6.0) if joints else {"ok": False}
            if not moved["ok"] and moved.get("error") != "not_reached":     # a little short is fine: the joints are measured
                return {"result": UNKNOWN, "why": "the arm can't get to where it would see the red block"}
            self._see()
            views.append(self._both())
            rough = self._better(views[0])
        views = self.views = views[1:]
        return judge_stack(*views)

    def tidy(self):
        """If the gripper still holds something, put it down on a clear place."""
        self._see()
        if self._fingers is not None and self._fingers > EMPTY:
            self.prims.go_pose("overview")
            self._see()
            x, y, yaw = self._spot()
            turn = self._turn(x, y, yaw)
            self._over(x, y, ABOVE, turn)
            self._over(x, y, RELEASE, turn)
            self.prims.set_gripper(1.0)
            self._over(x, y, ABOVE, turn)
        self.prims.go_pose("overview")

    def missing(self) -> str:
        """What keeps an AI from starting: a block that isn't there or that the arm can't reach. "" if all is well."""
        self.prims.go_pose("overview")
        seen: dict[str, dict] = {}
        for _ in range(2):
            self._see()
            for color in (self.color, *self.others):
                look = locate(self._image, self._joints, color) if self._image else {"seen": False}
                if not on_table(seen.get(color, {"seen": False})):
                    seen[color] = look
            if all(on_table(look) for look in seen.values()):
                break
            joints = reach(self._joints, FURTHER_BACK)
            if joints:
                self.prims.move_joints(joints, timeout=6.0)
        lost = [color for color, look in seen.items() if not on_table(look) or
                reach(self._joints, (look["x"], look["y"], AT), self._turn(look["x"], look["y"], look["yaw"])) is None]
        if not lost or self.look_at_stack()["result"] == WORKED:       # already stacked is fine too
            return ""
        return f"the camera doesn't find the {' and the '.join(lost)} block on the table within reach"
