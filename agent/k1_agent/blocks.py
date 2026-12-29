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
OPEN = -0.003                           # fingers further open than this hold nothing either
SAME_PLACE = 8.0                        # pixels a held block may shift in the picture between two arm poses
FIT = 3.0                               # pixels by which a block on the table may differ from its expected outline
ON_SPOT = 0.012                         # how far from the intended spot a block may end up, m
REACH_X, REACH_Y = (0.255, 0.325), (-0.055, 0.055)      # where it is put down: well in view from overview, and in reach
CLEAR = 0.078                           # this far from anything else on the table, so that the fingers have room
GIVE_UP = 3                             # rounds in a row that didn't work before it asks for a person
SETTLE = 0.6                            # s until the arm has really stopped
ASIDE, VIEW_HEIGHT, VIEW_FAR = 0.035, 0.15, 0.28      # a tower is looked at from above it and from this far to the side, m; no
#                                         further out than VIEW_FAR, where the wrist can't tilt enough and the fingers get in the way
TURNS = (0.0, 1.0, -1.0)                # if the camera can't tell, the gripper turns this far (rad) and it looks at the tower's other sides
GLIDE = 0.03                            # the longest way in or out in one move while a tower may stand there, m
LOOK_FROM = ((0.28, 0.0, 0.15), (0.235, 0.0, 0.15), (0.24, 0.09, 0.15), (0.24, -0.09, 0.15))    # grip points to find the
#                                         blocks of a tower from: the fingertips, 20 mm lower, must stay clear of its top
LOOK_WIDER = ((0.24, 0.16, 0.15), (0.24, -0.16, 0.15), (0.20, 0.0, 0.15))         # and for blocks that lie further to the sides
RUN = 6                                 # samples in a row that make a colour count, 0.5 mm of height each
LEVEL_FIT = 5.0                         # pixels, as FIT, to tell heights apart: a level too high or too low is off by 5 to 12
AGREE = 0.004                           # how far apart the two views may place the same block, m
NEAR, MOST_NUDGES, MOST_AIM_OFF = 0.003, 5, 0.15       # m from the goal that is good enough; tries; rad
NEUTRAL = (-0.068, -0.091, 0.0, -1.267, 0.0)            # the other joints of "overview"
USED = (0, 1, 2, 4)                     # the joints that place the gripper; wrist_roll stays 0, gripper_roll turns it
MARGIN, PURE = 80, 1.6                  # pixels to look around a blob; how much stronger its colour is than the other two
DIRECTIONS = np.array([[math.cos(a), math.sin(a)] for a in np.arange(24) * math.pi / 12])


def reach(start, point, roll: float = 0.0) -> list[float] | None:
    """The joints that hold the grip point at `point` (m, arm frame) with the gripper straight down, or None."""
    for first in (start, [math.atan2(point[1], point[0]), *NEUTRAL]):       # from some poses the search gets stuck
        joints = _solve(first, point, roll)
        if joints:
            return joints
    return None


def _solve(start, point, roll: float) -> list[float] | None:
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


def colors_below(jpeg: bytes, joints, look: dict, base: float) -> list[str]:
    """The colours of the blocks under one that stands at height `base`, from the top down: what the picture shows on the
    way from that block's lower edge to the table, on the side that the camera sees, along three lines."""
    from PIL import Image

    img = np.asarray(Image.open(io.BytesIO(jpeg)).convert("RGB")).astype(float)
    camera = sc.forward(joints, WRIST)["camera"]
    side = np.array([camera.t[0] - look["x"], camera.t[1] - look["y"]])
    side /= np.linalg.norm(side)
    best: list[str] = []
    for across in (0.0, -SIZE / 4, SIZE / 4):
        foot = np.array([look["x"], look["y"]]) + side * SIZE / 2 + np.array([-side[1], side[0]]) * across
        runs: list[list] = []
        for height in np.arange(base + SIZE / 2, -0.02, -0.0005):
            local = (np.array([*foot, height]) - np.array(camera.t)) @ np.array(camera.r)
            u, v = (round(float(c / local[2] * WRIST.focal + middle)) for c, middle in zip(local[:2], (sc.WIDTH / 2, sc.HEIGHT / 2)))
            if not (0 <= u < img.shape[1] and 0 <= v < img.shape[0]):
                break
            pixel = img[max(v - 1, 0):v + 2, max(u - 1, 0):u + 2].mean(axis=(0, 1))
            strong = int(pixel.argmax())
            pure = pixel[strong] > PURE * np.delete(pixel, strong).max() and pixel[strong] > 30
            color = ("red", "green", "blue")[strong] if pure else ""
            if runs and runs[-1][0] == color:
                runs[-1][1] += 1
            else:
                runs.append([color, 1])
        names = [color for color, length in runs if color and length >= RUN]
        names = [c for i, c in enumerate(names) if i == 0 or c != names[i - 1]][1:]        # the first one is the block itself
        best = max(best, names, key=len)
    return best


def judge_stack(views: list[dict], order: tuple) -> dict:
    """Is the tower of blocks `order` (colours from the bottom up) there? Each view, from its own place, holds the top
    block read as standing at every level: {0: on the table, 1: one block up...}, and "below": the colours under it. The
    views only agree on where the block is if the level is right, and a block that is still held moves with the hand."""
    top = order[-1]
    if not all(view[0]["seen"] for view in views):
        return {"result": UNKNOWN, "why": f"the camera doesn't see the {top} block clearly"}
    best = [min(range(len(order)), key=lambda level: view[level]["off"]) for view in views]
    level, (a, b) = best[0], (view[n] for view, n in zip(views, best))
    if best[0] != best[1] or max(a["off"], b["off"]) > LEVEL_FIT or math.dist((a["x"], a["y"]), (b["x"], b["y"])) > AGREE:
        return {"result": UNKNOWN, "why": f"the {top} block doesn't stand level at any height, or the hand still holds it"}
    if level == 0:
        return {"result": FAILED, "why": f"both views show the {top} block lying on the table"}
    if level < len(order) - 1:
        return {"result": FAILED, "why": f"both views show the {top} block only {level} block above the table"}
    wanted, seen = [*reversed(order[:-1])], [view["below"] for view in views]
    # from steeply above, a block can hide the next one: a view may miss a colour, but never swap two
    wrong = [s for s in seen if s != [c for c in wanted if c in s]]
    if wrong:
        return {"result": FAILED, "why": f"the {top} block is at the right height, but on " + ", on ".join(max(wrong, key=len))}
    if wanted in seen:
        return {"result": WORKED, "why": f"both views show the {top} block at the right height, standing on " + ", on ".join(wanted)}
    return {"result": UNKNOWN, "why": f"the {top} block is at the right height, but the camera doesn't see what it stands on"}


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
    """Looks at the blocks for a job (k1_agent.lab.coordinator): are they all there to work with, and do they stand on each
    other in the right order? It only moves the arm above them and looks."""

    round = 0

    def __init__(self, prims, order: tuple = ("blue", "red")):
        super().__init__(prims, color=order[-1], others=order[:-1])
        self.order = order                      # from the bottom up

    def _rise(self):
        """Straight up first, so that the arm doesn't sweep over what it may just have built."""
        self._joints = list(self.prims.observe()["joints"].values())
        x, y, z = sc.forward(self._joints, WRIST)["link6"].point(WRIST.grasp_offset)
        up = reach(self._joints, (x, y, VIEW_HEIGHT), self._joints[5]) if z < VIEW_HEIGHT else None
        if up:
            self.prims.move_joints(up, timeout=6.0)

    def _glide(self, point, roll: float = 0.0) -> dict:
        """Move the grip point to a place at VIEW_HEIGHT, the gripper turned by `roll`, in short parts: on a long way in or out the joints, each at its own
        pace, would let the fingers dip into a tower."""
        x, y, _ = sc.forward(self._joints, WRIST)["link6"].point(WRIST.grasp_offset)
        start, end = (math.hypot(x, y), math.atan2(y, x)), (math.hypot(*point[:2]), math.atan2(point[1], point[0]))
        parts, moved = max(1, math.ceil(abs(end[0] - start[0]) / GLIDE)), {"ok": False}
        for part in range(1, parts + 1):
            far, turn = (a + (b - a) * part / parts for a, b in zip(start, end))
            joints = reach(self._joints, (far * math.cos(turn), far * math.sin(turn), VIEW_HEIGHT), roll)
            if joints is None:
                return {"ok": False}
            moved = self.prims.move_joints(joints, timeout=6.0)
            if not moved["ok"] and moved.get("error") != "not_reached":     # a little short is fine: the joints are measured
                return moved
        return {**moved, "ok": True}

    def _levels(self, color: str) -> dict:
        """The last picture's block of that colour, read as standing at every level a tower has."""
        return {level: locate(self._image, self._joints, color, level * SIZE) if self._image else {"seen": False}
                for level in range(len(self.order))}

    @staticmethod
    def _better(levels: dict) -> dict:
        """The level that fits best, with "level"."""
        level = min(levels, key=lambda n: levels[n].get("off", math.inf))
        return {**levels[level], "level": level}

    def _find_all(self, places=LOOK_FROM, found: dict[str, dict] | None = None) -> dict[str, dict]:
        """Every block at the level that fits it best, from above the middle and, until all are found, from the sides."""
        found = {} if found is None else found

        def look_from(place):
            self._glide(place)
            self._see()
            for color in self.order:
                look = self._better(self._levels(color))
                if look["seen"] and look.get("off", math.inf) < found.get(color, {"off": math.inf})["off"]:
                    found[color] = look

        self._rise()                            # never through a tower: not even "overview" is safely above one
        for place in places:
            look_from(place)
            if len(found) == len(self.order) and all(map(on_table, found.values())):
                return found
        for look in list(found.values()):       # only half in the picture so far
            if not on_table(look):
                look_from((look["x"], look["y"], VIEW_HEIGHT))
        return found

    def look_at_stack(self) -> dict:
        """The answer of the first pair of views that can tell, or the first one's "can't tell"."""
        rough, answers = self._find_all().get(self.color), []
        for roll in TURNS:
            answer, rough = self._look_from_two_places(rough, roll)
            if answer["result"] != UNKNOWN:
                return answer
            answers.append(answer)
        return answers[0]

    def _look_from_two_places(self, rough: dict | None, roll: float) -> tuple[dict, dict | None]:
        """What two views of the tower say, with the gripper turned by `roll`, and where the top block is."""
        views = []
        for aside in (0.0, 0.0, ASIDE):         # the first one is only to get it into the middle of the picture
            if rough is None or "x" not in rough:
                return {"result": UNKNOWN, "why": f"the camera doesn't see the {self.color} block"}, rough
            far, turn = min(math.hypot(rough["x"], rough["y"]), VIEW_FAR), math.atan2(rough["y"], rough["x"])
            turn -= math.copysign(aside / far, turn)            # towards the middle, where there is always room
            if not self._glide((far * math.cos(turn), far * math.sin(turn)), roll)["ok"]:
                return {"result": UNKNOWN, "why": f"the arm can't get to where it would see the {self.color} block"}, rough
            self._see()
            view = self._levels(self.color)
            best = self._better(view)
            view["below"] = colors_below(self._image, self._joints, best, best["level"] * SIZE) if "x" in best and best["level"] else []
            rough = rough if views else best if "x" in best else rough
            views.append(view)
        self.views = views[1:]
        return judge_stack(self.views, self.order), rough

    def tidy(self) -> bool:
        """If the gripper still holds something, put it down where there is the most room. Did it?"""
        self._see()
        holds = self._fingers is not None and EMPTY < self._fingers < OPEN
        if holds:
            standing = [(look["x"], look["y"]) for look in self._find_all().values() if on_table(look)]
            x, y = max(((x, y) for x in np.linspace(*REACH_X, 5) for y in np.linspace(-0.1, 0.1, 9)),
                       key=lambda spot: min((math.dist(spot, other) for other in standing), default=-abs(spot[1])))
            self._over(x, y, ABOVE, 0.0)
            self._over(x, y, RELEASE, 0.0)
            self.prims.set_gripper(1.0)
            self._over(x, y, ABOVE, 0.0)
            self._rise()
        return holds

    def missing(self) -> str:
        """What keeps an AI from starting: a block that isn't there or that the arm can't reach. "" if all is well. Blocks
        that already stand on each other are fine, and may hide the ones below."""
        seen = self._find_all()
        for places in ((), LOOK_WIDER):
            seen = self._find_all(places, seen) if places else seen
            found = {color: look for color, look in seen.items() if on_table(look)}
            hidden = max((look["level"] for look in found.values()), default=0)
            lost = [color for color in self.order if color not in found]
            if len(lost) <= hidden:
                break
        far = [color for color, look in found.items() if
               reach(self._joints, (look["x"], look["y"], AT), self._turn(look["x"], look["y"], look["yaw"])) is None]
        if far or len(lost) > hidden:
            return f"the camera doesn't find the {' and the '.join(far + lost)} block on the table within reach"
        return ""


class RowCheck(StackCheck):
    """The same for blocks that should lie on the table, apart from each other. `wrong(places)` says what keeps blocks at
    these (x, y), in the order given, from being right, or ""."""

    def __init__(self, prims, order: tuple, wrong):
        super().__init__(prims, order)
        self.wrong = wrong

    def look_at_stack(self) -> dict:
        found = self._find_all((*LOOK_FROM, *LOOK_WIDER))
        high = [color for color in self.order if on_table(found.get(color, {"seen": False})) and found[color]["level"]]
        if high:
            return {"result": FAILED, "why": f"the {' and the '.join(high)} block still stands on another one"}
        lost = [color for color in self.order if not on_table(found.get(color, {"seen": False}))]
        if lost:
            holds = self._fingers is not None and EMPTY < self._fingers < OPEN
            return {"result": FAILED if holds else UNKNOWN, "why": "the gripper still holds something" if holds else
                    f"the camera doesn't see the {' and the '.join(lost)} block clearly"}
        why = self.wrong([(found[color]["x"], found[color]["y"]) for color in self.order])
        return {"result": FAILED, "why": why} if why else {"result": WORKED, "why": "all the blocks lie on the table, in a straight row with gaps"}
