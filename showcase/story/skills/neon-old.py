import math

L1 = 0.904
L2 = 1.0
DZ_BLOCK = 0.157
Z_TABLE_GRASP = 0.348


def fk(q1, q2):
    r = -L1 * math.sin(q1) + L2 * math.cos(q1 + q2)
    z = L1 * math.cos(q1) + L2 * math.sin(q1 + q2)
    return r, z


def solve_ik(r_val, z_val, pitch=-1.5708):
    max_rad = L1 + L2 - 0.04
    rad = math.hypot(r_val, z_val)
    if rad > max_rad:
        z_val = math.sqrt(max(0.04, max_rad * max_rad - r_val * r_val))
    s2 = (r_val * r_val + z_val * z_val - L1 * L1 - L2 * L2) / (2.0 * L1 * L2)
    if abs(s2) > 0.995:
        return None
    q2 = math.asin(s2)
    A = L2 * math.cos(q2)
    B = L1 + L2 * math.sin(q2)
    q1 = math.atan2(A * z_val - B * r_val, A * r_val + B * z_val)
    q3 = max(-1.56, min(1.56, pitch - q1 - q2))
    if not (-0.98 <= q1 <= 0.98 and -1.38 <= q2 <= 1.38 and -1.58 <= q3 <= 1.58):
        return None
    return q1, q2, q3


def get_state(k1):
    o = k1.observe()
    j = o["joints"]
    r_a, z_a = fk(j["shoulder_lift"], j["elbow_flex"])
    p_a = j["shoulder_lift"] + j["elbow_flex"] + j["wrist_flex"]
    return j["shoulder_pan"], r_a, z_a, p_a, o["gripper_measured"], o.get("steps_left", 99)


def move_prz(k1, pan, r_val, z_val, pitch=-1.5708, groll=0.0, wait_s=0.20, exact=False):
    pan = max(-0.98, min(0.98, pan))
    groll = max(-1.45, min(1.45, groll))
    sol = solve_ik(r_val, z_val, pitch)
    if sol is None:
        return False
    q1, q2, q3 = sol
    res = k1.move_joints({
        "shoulder_pan": pan,
        "shoulder_lift": q1,
        "elbow_flex": q2,
        "wrist_roll": 0.0,
        "wrist_flex": q3,
        "gripper_roll": groll,
    })
    if wait_s > 0:
        k1.wait(wait_s)
    if exact:
        p_a, r_a, z_a, _, _, _ = get_state(k1)
        dp = pan - p_a
        dr = r_val - r_a
        dz = z_val - z_a
        if abs(dp) > 0.010 or abs(dr) > 0.012 or abs(dz) > 0.025:
            p2 = max(-0.98, min(0.98, pan + 0.85 * dp))
            r2 = max(0.90, min(1.50, r_val + 0.85 * dr))
            z2 = z_val + 0.70 * dz
            sol2 = solve_ik(r2, z2, pitch)
            if sol2 is not None:
                q1b, q2b, q3b = sol2
                k1.move_joints({
                    "shoulder_pan": p2,
                    "shoulder_lift": q1b,
                    "elbow_flex": q2b,
                    "wrist_roll": 0.0,
                    "wrist_flex": q3b,
                    "gripper_roll": groll,
                })
                k1.wait(0.20)
    return res.get("ok", False)


def target_xy_for_z(z_eff, pitch_act):
    pts = [
        (0.348, 284.5, 302.0),
        (0.422, 286.1, 273.3),
        (0.472, 287.7, 257.1),
        (0.541, 289.6, 237.3),
        (0.647, 292.2, 212.5),
        (0.770, 294.5, 189.5),
    ]
    if z_eff <= pts[0][0]:
        tx, ty = pts[0][1], pts[0][2]
    elif z_eff >= pts[-1][0]:
        tx, ty = pts[-1][1], pts[-1][2]
    else:
        for i in range(len(pts) - 1):
            if pts[i][0] <= z_eff <= pts[i + 1][0]:
                t = (z_eff - pts[i][0]) / (pts[i + 1][0] - pts[i][0])
                tx = pts[i][1] + t * (pts[i + 1][1] - pts[i][1])
                ty = pts[i][2] + t * (pts[i + 1][2] - pts[i][2])
                break
    ty += 488.0 * (pitch_act - (-1.5708))
    return tx, ty


def find_color_initial(k1, color):
    for scan_pan in [0.0, -0.50, 0.50, -0.80, 0.80]:
        move_prz(k1, scan_pan, 1.24, 0.80, wait_s=0.15)
        b = k1.find_color(color).get("blobs", [])
        if b and b[0]["pixels"] > 200:
            p_act, r_act, z_act, pitch_act, _, _ = get_state(k1)
            tx, ty = target_xy_for_z(z_act, pitch_act)
            est_pan = p_act + (b[0]["x"] - tx) * 0.0022
            est_r = r_act - (b[0]["y"] - ty) * 0.0014
            est_r = max(0.95, min(1.48, est_r))
            return est_pan, est_r
    return None


def center_on_color(k1, color, z_align=0.55, block_level=0, init_pan=None, init_r=None, max_iters=7):
    if init_pan is None or init_r is None:
        est = find_color_initial(k1, color)
        if est is None:
            return None
        pan_cmd, r_cmd = est
    else:
        pan_cmd, r_cmd = init_pan, init_r

    z_above = min(0.90, z_align + 0.22)
    move_prz(k1, pan_cmd, r_cmd, z_above, wait_s=0.10)
    move_prz(k1, pan_cmd, r_cmd, z_align, wait_s=0.22)

    for _ in range(max_iters):
        p_act, r_act, z_act, pitch_act, _, _ = get_state(k1)
        z_eff = z_act - block_level * DZ_BLOCK
        tx, ty = target_xy_for_z(z_eff, pitch_act)
        b = k1.find_color(color).get("blobs", [])
        if not b:
            return None
        b0 = b[0]
        w = max(1, b0["right"] - b0["left"])
        h = max(1, b0["bottom"] - b0["top"])
        fill = b0["pixels"] / float(w * h)
        ex, ey = b0["x"] - tx, b0["y"] - ty
        if abs(ex) < 4.5 and abs(ey) < 4.5:
            return p_act, r_act, z_act, b0["pixels"], fill
        scale = max(0.7, min(1.3, (z_eff - 0.15) / 0.40))
        pan_cmd += ex * 0.0018 * scale
        r_cmd = max(0.90, min(1.50, r_cmd - ey * 0.0015 * scale))
        move_prz(k1, pan_cmd, r_cmd, z_align, wait_s=0.20)

    p_act, r_act, z_act, _, _, _ = get_state(k1)
    b = k1.find_color(color).get("blobs", [])
    b0 = b[0] if b else None
    fill = (b0["pixels"] / float(max(1, (b0["right"] - b0["left"]) * (b0["bottom"] - b0["top"])))) if b0 else 0.75
    return p_act, r_act, z_act, (b0["pixels"] if b0 else 0), fill


def pick_block(k1, color, block_level=0, retries=3):
    groll_schedule = [0.0, 0.785, -0.785]
    z_align = 0.55 + block_level * DZ_BLOCK
    z_grasp = Z_TABLE_GRASP + block_level * DZ_BLOCK
    for attempt in range(retries):
        k1.set_gripper(1.0, settle=0.4)
        info = center_on_color(k1, color, z_align=z_align, block_level=block_level)
        if not info:
            continue
        pan, r_val, _, _, fill = info
        groll = groll_schedule[attempt]
        if attempt == 0 and fill < 0.65:
            groll = 0.785
            groll_schedule[1] = 0.0
        move_prz(k1, pan, r_val, z_grasp, groll=groll, wait_s=0.25, exact=True)
        k1.set_gripper(0.0, settle=0.7)
        move_prz(k1, pan, r_val, 0.88, groll=groll, wait_s=0.20)
        _, _, _, _, gm2, _ = get_state(k1)
        if -0.025 < gm2 < -0.005:
            if abs(groll) > 0.05:
                move_prz(k1, pan, r_val, 0.88, groll=0.0, wait_s=0.20)
            return True, pan, r_val
        block_level = 0
        z_align = 0.55
        z_grasp = Z_TABLE_GRASP
    return False, 0.0, 0.0


def check_v2_view(k1, bt_pan, bt_r, pan_offset):
    pan_side = max(-0.95, min(0.95, bt_pan + pan_offset))
    r_side = max(1.02, bt_r - 0.16)
    move_prz(k1, pan_side, r_side, 0.76, pitch=-1.40, wait_s=0.30)
    p2, _, _, _, gm2, _ = get_state(k1)
    if gm2 < -0.005:
        return False, f"gripper not open at V2 (gm={gm2:.4f})", None
    v2 = {c: (k1.find_color(c).get("blobs", []) or [None])[0] for c in ["red", "blue", "green"]}
    r_b2, b_b2, g_b2 = v2["red"], v2["blue"], v2["green"]
    if not (r_b2 and b_b2 and g_b2):
        return False, f"V2: missing block(s) r={bool(r_b2)} b={bool(b_b2)} g={bool(g_b2)}", v2

    reasons = []
    s = 1.0 if bt_pan >= p2 else -1.0
    if not (s * (r_b2["x"] - b_b2["x"]) > 15.0 and s * (r_b2["x"] - g_b2["x"]) > 25.0 and s * (b_b2["x"] - g_b2["x"]) > -15.0):
        reasons.append(f"V2: wrong x-order g={g_b2['x']:.1f} b={b_b2['x']:.1f} r={r_b2['x']:.1f}")
    if not (r_b2["y"] > b_b2["y"] + 28.0 and b_b2["y"] > g_b2["y"] + 20.0):
        reasons.append(f"V2: wrong y-order g={g_b2['y']:.1f} b={b_b2['y']:.1f} r={r_b2['y']:.1f}")
    if r_b2["top"] > b_b2["bottom"] + 10 or b_b2["top"] > g_b2["bottom"] + 10:
        reasons.append("V2: vertical gap between blocks")
    d_rb = math.hypot(r_b2["x"] - b_b2["x"], r_b2["y"] - b_b2["y"])
    d_bg = math.hypot(b_b2["x"] - g_b2["x"], b_b2["y"] - g_b2["y"])
    if not (35.0 <= d_rb <= 135.0 and 20.0 <= d_bg <= 110.0):
        reasons.append(f"V2: spacing abnormal d_rb={d_rb:.1f} d_bg={d_bg:.1f}")
    if r_b2["pixels"] < 5500 or b_b2["pixels"] < 1200 or g_b2["pixels"] < 600:
        reasons.append(f"V2: small blobs r={r_b2['pixels']} b={b_b2['pixels']} g={g_b2['pixels']}")
    if g_b2["pixels"] > 3650:
        reasons.append(f"V2: green too exposed ({g_b2['pixels']}, blue likely off-center)")
    if r_b2["pixels"] <= b_b2["pixels"]:
        reasons.append(f"V2: red not larger than blue ({r_b2['pixels']} <= {b_b2['pixels']})")

    if reasons:
        return False, "; ".join(reasons), v2
    return True, f"V2(r={r_b2['pixels']},b={b_b2['pixels']},g={g_b2['pixels']},gm={gm2:.4f})", v2


def verify_tower(k1, bt_pan, bt_r):
    k1.wait(0.8)

    # View 1: Directly above tower
    move_prz(k1, bt_pan, bt_r, 0.96, wait_s=0.25)
    _, _, _, _, gm1, _ = get_state(k1)
    if gm1 < -0.005:
        return False, f"gripper not open (gm={gm1:.4f})"
    v1 = {c: (k1.find_color(c).get("blobs", []) or [None])[0] for c in ["red", "blue", "green"]}

    v1_reasons = []
    v1_uncertain = []
    r_b1, b_b1, g_b1 = v1["red"], v1["blue"], v1["green"]
    if not r_b1:
        v1_reasons.append("V1: red missing")
    else:
        if r_b1["pixels"] < 7500:
            v1_reasons.append(f"V1: red too small ({r_b1['pixels']})")
        if abs(r_b1["x"] - 293.0) > 38.0 or not (238.0 <= r_b1["y"] <= 305.0):
            v1_reasons.append(f"V1: red off-center ({r_b1['x']:.1f},{r_b1['y']:.1f})")
    if not b_b1:
        v1_reasons.append("V1: blue missing beneath red")
    elif r_b1:
        if abs(b_b1["x"] - r_b1["x"]) > 38.0:
            v1_reasons.append(f"V1: blue x misaligned ({b_b1['x']:.1f} vs {r_b1['x']:.1f})")
        if not (40.0 <= (r_b1["y"] - b_b1["y"]) <= 95.0):
            v1_reasons.append(f"V1: blue y offset abnormal ({r_b1['y'] - b_b1['y']:.1f})")
        if not (600 <= b_b1["pixels"] <= 4800):
            v1_reasons.append(f"V1: blue size abnormal ({b_b1['pixels']})")
    if not g_b1:
        v1_reasons.append("V1: green missing beneath blue")
    elif r_b1 and b_b1:
        if abs(g_b1["x"] - r_b1["x"]) > 45.0:
            v1_reasons.append(f"V1: green x misaligned ({g_b1['x']:.1f} vs {r_b1['x']:.1f})")
        if not (12.0 <= (b_b1["y"] - g_b1["y"]) <= 52.0):
            v1_reasons.append(f"V1: green y offset abnormal ({b_b1['y'] - g_b1['y']:.1f})")
        if g_b1["pixels"] > 3600:
            v1_reasons.append(f"V1: green too exposed ({g_b1['pixels']})")
        elif g_b1["pixels"] > 3150:
            v1_uncertain.append(f"V1: green exposure borderline ({g_b1['pixels']})")

    # View 2: Oblique offset-pan view clear of tower
    pan_off = -0.44 if bt_pan >= -0.20 else 0.38
    ok_v2, ev_v2, _ = check_v2_view(k1, bt_pan, bt_r, pan_off)

    if not v1_reasons and not ok_v2:
        alt_off = -0.36 if pan_off < 0 else 0.32
        ok_v2, ev_v2, _ = check_v2_view(k1, bt_pan, bt_r, alt_off)

    if not v1_reasons and not v1_uncertain and ok_v2:
        return True, f"V1(r={r_b1['pixels']},b={b_b1['pixels']},g={g_b1['pixels']}) & {ev_v2}"
    if not v1_reasons and (v1_uncertain or not ok_v2):
        return None, f"Borderline verification: {'; '.join(v1_uncertain + ([ev_v2] if not ok_v2 else []))}"
    return False, "; ".join(v1_reasons + ([ev_v2] if not ok_v2 else []))


def build_once(k1):
    k1.note("Locating green base block")
    g_info = center_on_color(k1, "green", z_align=0.55, block_level=0)
    if not g_info:
        return False, "green block not found", 0.0, 0.0
    g_pan, g_r, _, _, _ = g_info

    bt_pan, bt_r = g_pan, g_r
    blue_placed = False
    blue_elevated = False
    for b_try in range(2):
        if b_try > 0 and not blue_elevated:
            k1.note("Re-locating green before retrying blue")
            g_re = center_on_color(k1, "green", z_align=0.55, block_level=0)
            if g_re:
                g_pan, g_r = g_re[0], g_re[1]
        k1.note("Picking blue block")
        ok_b, _, _ = pick_block(k1, "blue", block_level=1 if blue_elevated else 0)
        if not ok_b:
            return False, "failed to pick blue block", g_pan, g_r
        k1.note("Placing blue on green")
        move_prz(k1, g_pan, g_r, 0.86, wait_s=0.18, exact=True)
        move_prz(k1, g_pan, g_r, Z_TABLE_GRASP + DZ_BLOCK + 0.015, wait_s=0.25, exact=True)
        k1.set_gripper(1.0, settle=0.6)
        move_prz(k1, g_pan, g_r, 0.90, wait_s=0.20)
        b_top = center_on_color(k1, "blue", z_align=0.72, block_level=1, init_pan=g_pan, init_r=g_r, max_iters=4)
        if b_top and b_top[3] > 8000 and abs(b_top[0] - g_pan) < 0.055 and abs(b_top[1] - g_r) < 0.045:
            bt_pan, bt_r = b_top[0], b_top[1]
            blue_placed = True
            break
        blue_elevated = bool(b_top and b_top[3] > 8200)
    if not blue_placed:
        return False, "blue did not stay centered on green", g_pan, g_r

    for _ in range(2):
        k1.note("Picking red block")
        ok_r, _, _ = pick_block(k1, "red", block_level=0)
        if not ok_r:
            return False, "failed to pick red block", bt_pan, bt_r
        k1.note("Placing red on blue")
        move_prz(k1, bt_pan, bt_r, 0.90, wait_s=0.18, exact=True)
        move_prz(k1, bt_pan, bt_r, Z_TABLE_GRASP + 2 * DZ_BLOCK + 0.015, wait_s=0.25, exact=True)
        k1.set_gripper(1.0, settle=0.6)
        move_prz(k1, bt_pan, bt_r, 0.96, wait_s=0.25)

        k1.note("Verifying finished tower from two viewpoints")
        verdict, ev = verify_tower(k1, bt_pan, bt_r)
        if verdict is True:
            return True, ev, bt_pan, bt_r
        _, _, _, _, _, steps_left = get_state(k1)
        if steps_left < 35:
            return verdict, ev, bt_pan, bt_r
        b_chk = center_on_color(k1, "blue", z_align=0.72, block_level=1, init_pan=bt_pan, init_r=bt_r, max_iters=3)
        if b_chk and b_chk[3] > 8000 and abs(b_chk[0] - bt_pan) < 0.06 and abs(b_chk[1] - bt_r) < 0.05:
            bt_pan, bt_r = b_chk[0], b_chk[1]
            k1.note("Blue still on green; retrying red placement")
            continue
        return verdict, ev, bt_pan, bt_r

    return False, "red placement retries exhausted", bt_pan, bt_r


def run(k1):
    verdict, ev, _, _ = build_once(k1)
    if verdict is True:
        return {"task_done": True, "evidence": ev}
    _, _, _, _, _, steps_left = get_state(k1)
    if verdict is False and steps_left >= 55:
        k1.note("First build attempt failed; retrying full build")
        verdict2, ev2, _, _ = build_once(k1)
        return {"task_done": verdict2, "evidence": ev2}
    return {"task_done": verdict, "evidence": ev}
