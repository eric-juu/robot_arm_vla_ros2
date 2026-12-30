"""Finds the dev board in the wrist camera's picture and presses the button whose saved pose above_<button> the arm is
at, wherever the board is now. Then checks the board's lights. No AI, and nothing the simulator knows. See the .md."""
import math

# ---- numbers to measure again on another arm, camera or bench ----
USUAL = (280.0, 0.0, 0.0)           # where this program sees the board when it is in its usual place: x, y (mm), turn (degrees)
CAMERA = (0.015, -0.0105, 0.080)    # the camera on the wrist (m), how far it tilts down (rad), its focal length (pixels)
TILT, FOCAL = 0.59, 448.6
ABOVE, HOVER, NEAR, PRESS = 40.0, 12.0, 3.0, -3.0    # heights over the button (mm): the saved pose, clear of the parts, just over it, pushing it
CLOSE, NUDGES, MOST_OFF = 0.4, 6, 0.12   # over the button: sideways error that is good enough (mm), tries, most to aim off (rad)
LIFT, LIFTS, CLEAR = 0.01, 15, 4.2  # off the button: the shoulder lifts in such steps (rad), at most so many, until the tip is this high (mm)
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
# the buttons, and the lights that show what the chip (soc) and the FPGA do: a red and a green one in each package
BUTTONS = {"sw1": (60.7, 46.5), "sw2": (65.4, 46.5), "sw3": (70.1, 46.5), "sw4": (74.9, 46.5), "fpga_rst": (76.1, 42.0),
           "rst": (7.2, 37.7), "sw8": (83.7, 45.7), "sw9": (87.9, 45.7)}
LIGHTS = {"soc_a_red": (39.99, 43.485), "soc_a_green": (41.39, 43.485), "soc_b_red": (44.94, 43.485),
          "soc_b_green": (46.34, 43.485), "fpga_a_red": (91.3, 44.882), "fpga_a_green": (92.7, 44.882),
          "fpga_b_red": (96.13, 44.882), "fpga_b_green": (97.53, 44.882)}
# how strong a light's colour is: off up to the first number, on from the second. Measured: red off up to 9, on from 26;
# green off up to 19 (33 beside a lit red one), on from 31 in one look, but rarely below 40
DARK_LIT = {"red": (13, 20), "green": (24, 42)}
CLOSER, LEAN = (45.0, 40.0), 0.3    # to see the lights: the tip this far short of them and this high (mm), leaning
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


def reach(start, goal, lean=0.0):
    """The joints that put the tip at `goal` (mm), starting from the joints `start`, and pointing
    straight down or leaning outwards (`lean` is the sine of that angle)."""
    joints, used = list(start), (0, 1, 2, 4)

    def error(q):
        point, along = tip(q)
        flat = math.hypot(point[0] - 45, point[1])
        sideways = along[0] * (point[0] - 45) / flat + along[1] * point[1] / flat
        return [goal[k] - point[k] for k in range(3)] + [100 * (lean - sideways)]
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


def camera(joints):
    """Where the camera is (mm), and its directions right, down and ahead, in the arm's frame."""
    r, t = wrist(joints)
    c, s = math.cos(TILT), math.sin(TILT)
    return ([1000 * v for v in ahead(r, t, CAMERA)], [-row[1] for row in r], [-c * row[2] - s * row[0] for row in r],
            [c * row[0] - s * row[2] for row in r])


def colors(k1, joints, place, names):
    """How strong the colour of each light is in the picture: {name: strength}, or None if one isn't in view."""
    eye, right, down, out = camera(joints)
    found = {}
    for name in names:
        point = [a - b for a, b in zip((*to_table(place, *LIGHTS[name]), SURFACE + 1.1), eye)]
        depth = sum(a * b for a, b in zip(out, point))
        u = int(320 + FOCAL * sum(a * b for a, b in zip(right, point)) / depth)
        v = int(240 + FOCAL * sum(a * b for a, b in zip(down, point)) / depth)
        part = k1.color_region(u - 2, v - 2, u + 3, v + 3)
        if not part["ok"] or len(part["pixels"]) != 25:
            return None
        a, b = (0, 1) if name.endswith("red") else (1, 2)       # red has more red than green, green more green than blue
        color = [p[a] - p[b] for p in part["pixels"]]
        found[name] = max(sum(color[5 * (y + m) + x + n] for m in range(3) for n in range(3)) / 9
                          for y in range(3) for x in range(3))
    return found


def lit(looks):
    """Which lights are on, or None if it isn't clear. The stronger of two looks counts: the picture's compression
    sometimes washes out such a small spot."""
    if None in looks:
        return None
    on = []
    for name in looks[0]:                                       # each red one comes before its green neighbour
        dark, bright = DARK_LIT[name.split("_")[-1]]
        if name.replace("green", "red") in on:
            dark = 36                                           # it colours its neighbour a little
        strength = max(look[name] for look in looks)
        if strength >= bright:
            on.append(name)
        elif strength > dark:
            return None
    return on


def verdict(button, before, after):
    """Did the press work, as far as the lights can tell?"""
    if before is None or after is None:
        return "can't tell"
    if before != after:
        return "confirmed"
    if button == "rst" and not after:               # after a reset one is always on
        return "missed"
    if button in ("sw1", "sw2", "sw3", "sw4") and before:       # each switches a light while the chip runs
        return "missed"
    return "missed" if button in ("sw8", "sw9") else "can't tell"


def find_board(k1, joints):
    """Where the board is, and how well the picture matches the map there (1 is perfect)."""
    sums = picture(k1)
    if sums is None:
        return None, 0.0
    eye, right, down, out = camera(joints)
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
    on_board = (x, y)
    x, y = to_table([a + b - c for a, b, c in zip((280.0, 0.0, 0.0), place, USUAL)], x, y)
    poses = [reach(saved, (x, y, point[2] + h - ABOVE)) for h in (ABOVE, HOVER, NEAR, PRESS)]
    if None in poses:
        return refuse("the button is out of reach")
    above, hover, near, press = poses
    button = min(BUTTONS, key=lambda b: math.dist(BUTTONS[b], on_board))
    names = [n for n in LIGHTS if n.startswith("fpga" if button in ("fpga_rst", "sw8", "sw9") else "soc")]
    spot = to_table(place, *[sum(LIGHTS[n][k] for n in names) / len(names) for k in (0, 1)])
    short = 1 - CLOSER[0] / math.hypot(spot[0] - 45, spot[1])
    closer = reach(above, (45 + (spot[0] - 45) * short, spot[1] * short, SURFACE + 1.6 + CLOSER[1]), LEAN)

    def check():
        """The lights from close by; the arm always comes from above the button, so that both pictures are alike."""
        looks = []
        for shift in (0.0, 0.012):                              # rad: moves the picture by a few pixels
            if closer is None or not go([p + shift * (n in (0, 4)) for n, p in enumerate(closer)])["ok"]:
                return None
            k1.wait(1.0)
            seen = k1.observe()["joints"]
            looks.append(colors(k1, [seen[n] for n in NAMES], place, names))
        return lit(looks)

    if not go(above)["ok"]:
        return {**refuse("something is in the way"), **report}
    before = check()
    if not go(above)["ok"]:
        return {**refuse("something is in the way"), **report}
    # friction and gravity leave the arm a millimetre or two beside its goal, differently each time: measure and aim
    # off, first well over the connectors next to the buttons, then just over the button
    aim_off, off = [0.0] * 6, 0.0
    for goal in (hover, near):
        for tries in range(NUDGES):
            if not go([g + o for g, o in zip(goal, aim_off)])["ok"]:
                go(above)
                return {**refuse("something is in the way"), **report}
            k1.wait(0.4)
            seen = k1.observe()["joints"]
            at, _ = tip([seen[n] for n in NAMES])
            off = math.hypot(at[0] - x, at[1] - y)
            if off <= CLOSE:
                break
            aim_off = [max(-MOST_OFF, min(MOST_OFF, o + g - seen[n])) for o, g, n in zip(aim_off, goal, NAMES)]
    report["aim_error_mm"] = round(off, 1)
    press = [p + o for p, o in zip(press, aim_off)]
    go(press)                                               # stopping a little short is expected: the button pushes back
    k1.wait(0.4)
    # off the button: friction lets the other joints start before the shoulder, which would swing the tip into the part
    # beside the button. So the shoulder lifts it alone, up and slightly outwards, until the tip really is above the parts
    for tries in range(LIFTS):
        press[1] += LIFT
        k1.move_joints(dict(zip(NAMES, press)), timeout=1.0)
        k1.wait(0.15)
        seen = k1.observe()["joints"]
        at, _ = tip([seen[n] for n in NAMES])
        if at[2] - SURFACE - 1.6 >= CLEAR:
            break
    back = go(above)
    after = check() if back["ok"] else None
    report.update(button=button, press=verdict(button, before, after), lights_before=before, lights_after=after)
    k1.note("press-moved-button: " + button + " " + report["press"])
    if report["press"] == "missed":
        return {"ok": False, "reason": "the lights show that the press missed", "pushed": True, **report}
    return {"ok": back["ok"], "pushed": True, **report}
