"""Finds the dev board in the wrist camera's picture and presses the button whose saved pose above_<button> the arm is
at, wherever the board is now. Looks and calculates; no AI, and nothing the simulator knows. See the .md file."""
import math

# ---- numbers to measure again on another arm, camera or bench ----
USUAL = (280.0, 0.0, 0.0)           # where this program sees the board when it is in its usual place: x, y (mm), turn (degrees)
CAMERA = (0.015, -0.0105, 0.080)    # the camera on the wrist (m), how far it tilts down (rad), its focal length (pixels)
TILT, FOCAL = 0.59, 448.6
ABOVE, NEAR, PRESS = 40.0, 3.0, -3.0    # heights over the button (mm): the saved pose, just over it, and pushing it
STYLUS = 0.145                      # from the last joint to the stylus's tip (m)

# ---- the board: how bright it is every STEP mm (0 dark to 9 light, "." not used), and how high its parts are ----
STEP = 2.5
MAP = """
0253300114455555555556656999999999799245
0108824444555555555555245889988889999115
1133315324455555556655226666666777778216
3424430224455555656656346455566667788245
9933362224455555555664136555555567777245
9953453234455555555668017555555667774237
6735331133555555556664004555895566775416
2322212236575755555555334555565565778436
2321614527575655555555655555556666778527
2222225517486755556665676555566666778657
5525224304566555556665666566666676778635
7744355311466553644445555566666666772525
7754422103544545555553556666666777777506
5745531205554444555664666666777777888508
2145333524443333334455544444445455666407
2456331033344444444455455555566666765507
205542111111354.....43333467777656543433
112034444434444.....3345545445948754....
240022221222222.....1227797888967875....
3104555555555663100212256566767577553334
0002010111112120010212253344445235543003
0143333334445553121333476766638666442214
"""
PARTS = [(20.5, 96.0, 33.3, 40.0, 5.2), (22.2, 93.5, -1.0, 33.4, 4.2), (63.4, 83.1, 6.7, 26.4, 5.6),
         (54.5, 58.7, 3.5, 19.0, 12.7), (-1.5, 9.0, 25.5, 34.5, 3.3), (-1.5, 9.0, 8.5, 17.5, 3.3),
         (-2.0, 4.0, 39.4, 44.6, 6.0), (8.7, 39.6, 45.5, 66.0, 6.5), (39.8, 55.6, 45.4, 54.8, 9.0),
         (58.0, 73.4, 50.3, 70.0, 6.5), (76.0, 91.4, 50.3, 70.0, 6.5)]
SURFACE = 12.0                      # the board's top above the table
MOST_MM, MOST_DEG, LEAST_MATCH, GOOD_MATCH = 30.0, 30.0, 0.58, 0.65
# the joints: where each is from the one before it (m), and what it turns around
CHAIN = [((0.045, 0, 0.07), "z"), ((0, -0.0001, 0.055), "y"), ((0.033, -0.0001, 0.179), "y"), ((0.0845, 0, 0), "x"),
         ((0.08435, 0.00065, 0), "y"), ((0.061387, 0, 0), "x")]
NAMES = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_roll", "wrist_flex", "gripper_roll"]
LEFT, TOP, RIGHT, BOTTOM = 60, 20, 580, 364     # the part of the picture that can show the board


def turned(r, axis, angle):
    """The rotation r, turned by `angle` about its own -axis (all joints of this arm turn that way)."""
    c, s = math.cos(angle), -math.sin(angle)
    i, j = {"x": (1, 2), "y": (2, 0), "z": (0, 1)}[axis]
    out = [row[:] for row in r]
    for row, new in zip(r, out):
        new[i], new[j] = c * row[i] + s * row[j], c * row[j] - s * row[i]
    return out


def ahead(r, t, v):
    return [t[k] + sum(r[k][n] * v[n] for n in range(3)) for k in range(3)]


def wrist(joints):
    """The last joint's rotation and position (m) in the arm's frame."""
    r, t = [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0, 0, 0]
    for (offset, axis), angle in zip(CHAIN, joints):
        t = ahead(r, t, offset)
        r = turned(r, axis, angle)
    return r, t


def tip(joints):
    r, t = wrist(joints)
    return [1000 * v for v in ahead(r, t, (STYLUS, 0, 0))], [row[0] for row in r]


def reach(start, goal):
    """The joints that put the tip at `goal` (mm), pointing straight down, starting from the joints `start`."""
    joints, used = list(start), (0, 1, 2, 4)

    def error(q):
        point, along = tip(q)
        flat = math.hypot(point[0] - 45, point[1])
        sideways = along[0] * (point[0] - 45) / flat + along[1] * point[1] / flat
        return [goal[k] - point[k] for k in range(3)] + [-100 * sideways]
    for _ in range(12):
        e = error(joints)
        if max(abs(v) for v in e) < 0.005:
            return joints
        rows = [[0.0] * 4 + [e[k]] for k in range(4)]
        for n, j in enumerate(used):
            moved = joints[:]
            moved[j] += 1e-4
            for k, v in enumerate(error(moved)):
                rows[k][n] = (e[k] - v) / 1e-4
        for n in range(4):                                  # solve the four equations
            best = max(range(n, 4), key=lambda k: abs(rows[k][n]))
            rows[n], rows[best] = rows[best], rows[n]
            for k in range(4):
                if k != n:
                    f = rows[k][n] / rows[n][n]
                    rows[k] = [a - f * b for a, b in zip(rows[k], rows[n])]
        for n, j in enumerate(used):
            joints[j] += max(-0.3, min(0.3, rows[n][4] / rows[n][n]))
    return None


def to_table(place, x, y):
    """A point of the board (mm, as on its drawing) in the arm's frame, for a board at place = (x, y, turn)."""
    c, s = math.cos(math.radians(place[2])), math.sin(math.radians(place[2]))
    along, across = y - 27.5, 50.0 - x
    return place[0] + c * along - s * across, place[1] + s * along + c * across


def to_board(place, x, y):
    c, s = math.cos(math.radians(place[2])), math.sin(math.radians(place[2]))
    dx, dy = x - place[0], y - place[1]
    return 50.0 - (c * dy - s * dx), 27.5 + c * dx + s * dy


def points(around):
    """The map as (along, across, height, brightness), each averaged with its neighbours up to `around` steps away."""
    lines, out = MAP.split(), []
    for row, line in enumerate(lines):
        for column, digit in enumerate(line):
            if digit != ".":
                near = [int(d) for l in lines[max(0, row - around):row + around + 1]
                        for d in l[max(0, column - around):column + around + 1] if d != "."]
                x, y = (column + 0.5) * STEP, (row + 0.5) * STEP
                height = max([0.0] + [p[4] for p in PARTS if p[0] <= x <= p[1] and p[2] <= y <= p[3]])
                out.append((y - 27.5, 50.0 - x, SURFACE + height, sum(near) / len(near)))
    for k in range(-2, 24):                             # and the table on both sides of it, which is lighter
        out += [(k * STEP - 27.5, 50.0 - x, 0.0, 9.0) for x in (-9.0, 109.0)]
    return out


def picture(k1):
    """The camera's picture, blurred to the map's coarseness: a function from a pixel to its brightness."""
    width, sums = RIGHT - LEFT, [[0] * (RIGHT - LEFT + 1)]
    for top in range(TOP, BOTTOM, 38):
        part = k1.gray_region(LEFT, top, RIGHT, min(top + 38, BOTTOM))
        if not part["ok"]:
            return None
        for n in range(part["height"]):
            line, total = [0], 0
            for value, above in zip(part["pixels"][n * width:(n + 1) * width], sums[-1][1:]):
                total += value
                line.append(total + above)
            sums.append(line)
    return sums


def find_board(k1, joints):
    """Where the board is, and how well the picture matches the map there (1 is perfect)."""
    sums = picture(k1)
    if sums is None:
        return None, 0.0
    r, t = wrist(joints)
    c, s = math.cos(TILT), math.sin(TILT)
    right = [-row[1] for row in r]
    down = [-c * row[2] - s * row[0] for row in r]
    out = [c * row[0] - s * row[2] for row in r]
    eye = [1000 * v for v in ahead(r, t, CAMERA)]
    maps = {2: points(0), 8: points(1)}         # half the width of the blur in pixels -> the map to compare with

    def match(place, blur=2, every=1):
        if any(abs(p - q) > m for p, q, m in zip(place, USUAL, (MOST_MM + 3, MOST_MM + 3, MOST_DEG + 3))):
            return 0.0
        board = maps[blur]
        co, si = math.cos(math.radians(place[2])), math.sin(math.radians(place[2]))
        ox, oy = place[0] - eye[0], place[1] - eye[1]
        n = sa = sb = saa = sbb = sab = 0
        for along, across, height, a in board[::every]:
            x, y, z = ox + co * along - si * across, oy + si * along + co * across, height - eye[2]
            depth = out[0] * x + out[1] * y + out[2] * z
            u = int(320.5 + FOCAL * (right[0] * x + right[1] * y + right[2] * z) / depth) - LEFT
            v = int(240.5 + FOCAL * (down[0] * x + down[1] * y + down[2] * z) / depth) - TOP
            if u < blur or v < blur or u >= RIGHT - LEFT - blur or v >= BOTTOM - TOP - blur:
                continue
            if v + TOP > 220 - blur and 174 - blur < u + LEFT + (v + TOP - 220) * 0.6 and u + LEFT < 350 + blur:      # behind the gripper
                continue
            low, high = sums[v - blur], sums[v + blur + 1]
            b = high[u + blur + 1] - high[u - blur] - low[u + blur + 1] + low[u - blur]
            n, sa, sb, saa, sbb, sab = n + 1, sa + a, sb + b, saa + a * a, sbb + b * b, sab + a * b
        if n * every < 0.4 * len(board):
            return 0.0
        seen = min(1.0, n * every / len(board) / 0.75)
        spread = (n * saa - sa * sa) * (n * sbb - sb * sb)
        return seen * (n * sab - sa * sb) / math.sqrt(spread) if spread > 0 else 0.0

    def improve(place, blur, step, least):
        score = match(place, blur)
        while step > least:
            better = max((match(p, blur), p) for k in range(3) for d in (-step, step)
                         for p in [tuple(v + d * (n == k) for n, v in enumerate(place))])
            if better[0] > score:
                score, place = better
            else:
                step /= 2
        return score, place

    steps = [5.0 * k for k in range(-6, 7)]
    rough = [(match(p, 8, 3), p) for dx in steps for dy in steps for turn in steps
             for p in [(USUAL[0] + dx, USUAL[1] + dy, USUAL[2] + turn)]]
    closer = [improve(place, 8, 2.5, 1.0) for _, place in sorted(rough, reverse=True)[:40]]
    score, place = max(improve(place, 2, 1.0, 0.05) for _, place in sorted(closer, reverse=True)[:14])
    return place, score


def run(k1):
    def refuse(reason):
        k1.note("press-moved-button: " + reason)
        return {"ok": False, "reason": reason}

    def go(joints):
        return k1.move_joints(dict(zip(NAMES, joints)))

    now = k1.move_joints({})                                # moves nothing; tells where the arm was sent
    if not now["ok"]:
        return refuse("the arm isn't ready: " + str(now.get("message")))
    saved = [now["joints"][n] + now["residuals"][n] for n in NAMES]
    point, along = tip(saved)
    x, y = to_board((280.0, 0.0, 0.0), point[0], point[1])
    height = point[2] - SURFACE - 1.6
    if along[2] > -0.995 or abs(height - ABOVE) > 6 or not (0 < x < 100 and 0 < y < 55):
        return refuse("start from the saved pose above_<button>; nothing was pressed")

    if not k1.go_pose("overview")["ok"]:
        return refuse("could not reach overview")
    def look():
        k1.wait(1.5)
        seen = k1.observe()["joints"]
        joints = [seen[n] for n in NAMES]
        return joints, find_board(k1, joints)

    joints, (place, score) = look()
    if score < GOOD_MATCH:                                  # the gripper may hide a board that is close: look from further back
        spot, _ = tip(joints)
        back = reach(joints, (spot[0] - 25, spot[1], spot[2]))
        if back and go(back)["ok"]:
            _, again = look()
            if again[1] > score:
                place, score = again
    if place is None or score < LEAST_MATCH:
        return refuse("could not find the board in the picture (match " + str(round(score, 2)) + ")")
    moved = [round(a - b, 1) for a, b in zip(place, USUAL)]
    if max(abs(moved[0]), abs(moved[1])) > MOST_MM or abs(moved[2]) > MOST_DEG:
        return refuse("the board moved too far: " + str(moved))
    report = {"moved_x_mm": moved[0], "moved_y_mm": moved[1], "turned_deg": moved[2], "match": round(score, 2)}
    k1.note("press-moved-button: board moved " + str(report))

    # the same point of the board, where it is now
    x, y = to_table([a + b - c for a, b, c in zip((280.0, 0.0, 0.0), place, USUAL)], x, y)
    poses = [reach(saved, (x, y, point[2] + h - ABOVE)) for h in (ABOVE, NEAR, PRESS)]
    if None in poses:
        return refuse("the button is out of reach")
    above, near, press = poses
    for joints in (above, near):
        if not go(joints)["ok"]:
            go(above)
            return {**refuse("something is in the way"), **report}
        k1.wait(0.5)
    go(press)                                               # stopping a little short is expected: the button pushes back
    k1.wait(0.4)
    go(near)
    back = go(above)
    return {"ok": back["ok"], "pushed": True, **report}
