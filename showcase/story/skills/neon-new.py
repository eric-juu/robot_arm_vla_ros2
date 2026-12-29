import math

L1 = 0.904
L2 = 1.0
DZ_BLOCK = 0.157
Z_GRASP = 0.348


def z_comp(r):
    return 0.29 * (r - 1.20)


def target_xy(r):
    return 289.8, 241.3 - 19.0 * (r - 1.20)


def fk(q1, q2):
    r = -L1 * math.sin(q1) + L2 * math.cos(q1 + q2)
    z = L1 * math.cos(q1) + L2 * math.sin(q1 + q2)
    return r, z


def solve_ik(r_val, z_val, pitch=-1.5708):
    max_rad = L1 + L2 - 0.03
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
    if not (-0.99 <= q1 <= 0.99 and -1.39 <= q2 <= 1.39):
        return None
    return q1, q2, q3


def get_obs(k1):
    o = k1.observe()
    j = o["joints"]
    r_a, z_a = fk(j["shoulder_lift"], j["elbow_flex"])
    return o, j, j["shoulder_pan"], r_a, z_a


def move_exact(k1, pan, r, z, roll=0.0, pitch=-1.5708, settle=0.22, cur_j=None, holding=False, verify_tol=None):
    if cur_j is None:
        _, cur_j, _, _, _ = get_obs(k1)
    pan = max(-0.95, min(0.95, pan))
    r = max(0.88, min(1.58, r))
    roll = max(-1.48, min(1.48, roll))
    sol = solve_ik(r, z, pitch=pitch)
    if sol is None:
        return None
    q1, q2, q3 = sol
    h1 = 0.003 if holding else 0.0
    h2 = 0.004 if holding else 0.0
    c0 = pan + (0.0015 if pan > cur_j["shoulder_pan"] else -0.0015)
    if q1 > cur_j["shoulder_lift"] + 0.002:
        c1 = q1 + 0.039 + h1
    elif q1 < cur_j["shoulder_lift"] - 0.002:
        c1 = q1 + 0.001 + h1
    else:
        c1 = q1 + 0.020 + h1
    if q2 > cur_j["elbow_flex"] + 0.002:
        c2 = q2 + 0.031 + h2
    elif q2 < cur_j["elbow_flex"] - 0.002:
        c2 = q2 - 0.010 + h2
    else:
        c2 = q2 + 0.010 + h2
    c3 = q3 + (0.0045 if q3 > cur_j["wrist_flex"] else -0.0045)
    c0 = max(-0.99, min(0.99, c0))
    c1 = max(-0.99, min(0.99, c1))
    c2 = max(-1.39, min(1.39, c2))
    c3 = max(-1.58, min(1.58, c3))
    res = k1.move_joints([c0, c1, c2, 0.0, c3, roll])
    if not res.get("ok"):
        return None
    dp = abs(pan - cur_j["shoulder_pan"])
    dr_m = abs(r - fk(cur_j["shoulder_lift"], cur_j["elbow_flex"])[0])
    wt = max(settle, 0.18 + 0.55 * dp + 0.35 * dr_m)
    k1.wait(min(0.65, wt))
    o, j, pa, ra, za = get_obs(k1)
    if verify_tol is not None:
        if abs(pa - pan) > verify_tol or abs(ra - r) > verify_tol or abs(za - z) > verify_tol + 0.008:
            sol2 = solve_ik(r + (r - ra) * 0.5, z + (z - za) * 0.5, pitch=pitch)
            if sol2:
                q1b, q2b, q3b = sol2
                c0b = max(-0.99, min(0.99, pan + (pan - pa) * 0.6))
                c1b = max(-0.99, min(0.99, q1b + (0.039 if q1b > j["shoulder_lift"] + 0.002 else (0.001 if q1b < j["shoulder_lift"] - 0.002 else 0.020)) + h1))
                c2b = max(-1.39, min(1.39, q2b + (0.031 if q2b > j["elbow_flex"] + 0.002 else (-0.010 if q2b < j["elbow_flex"] - 0.002 else 0.010)) + h2))
                c3b = max(-1.58, min(1.58, q3b + (0.0045 if q3b > j["wrist_flex"] else -0.0045)))
                k1.move_joints([c0b, c1b, c2b, 0.0, c3b, roll])
                k1.wait(0.25)
                o, j, pa, ra, za = get_obs(k1)
    return pa, ra, za, j, o


def estimate_angle(k1, color, blob):
    l = max(0, blob["left"] - 4)
    t = max(0, blob["top"] - 4)
    r = min(640, blob["right"] + 4)
    b = min(480, blob["bottom"] + 4)
    if (r - l) * (b - t) > 19000:
        cx, cy = int(blob["x"]), int(blob["y"])
        l, r = max(0, cx - 65), min(640, cx + 65)
        t, b = max(0, cy - 65), min(480, cy + 65)
    cr = k1.color_region(l, t, r, b)
    if not cr.get("ok"):
        return 0.0
    pxs = cr["pixels"]
    w, h = cr["width"], cr["height"]
    pts = []
    for y in range(0, h, 2):
        row = y * w
        for x in range(0, w, 2):
            R, G, B = pxs[row + x]
            if color == "red":
                ok = (R > G + 40 and R > B + 40 and R > 60)
            elif color == "green":
                ok = (G > R + 20 and G > B + 15 and G > 55)
            else:
                ok = (B > R + 40 and B > G + 20 and B > 65)
            if ok:
                pts.append((x, y))
    if len(pts) < 30:
        return 0.0
    best_a, best_area = 0.0, 1e18
    for deg in range(-45, 45, 3):
        a = math.radians(deg)
        ca, sa = math.cos(a), math.sin(a)
        minu = 1e9; maxu = -1e9; minv = 1e9; maxv = -1e9
        for x, y in pts:
            u = x * ca + y * sa
            v = -x * sa + y * ca
            if u < minu: minu = u
            if u > maxu: maxu = u
            if v < minv: minv = v
            if v > maxv: maxv = v
        area = (maxu - minu) * (maxv - minv)
        if area < best_area:
            best_area = area
            best_a = a
    best_deg = round(math.degrees(best_a))
    for deg in range(best_deg - 3, best_deg + 4):
        a = math.radians(deg)
        ca, sa = math.cos(a), math.sin(a)
        minu = 1e9; maxu = -1e9; minv = 1e9; maxv = -1e9
        for x, y in pts:
            u = x * ca + y * sa
            v = -x * sa + y * ca
            if u < minu: minu = u
            if u > maxu: maxu = u
            if v < minv: minv = v
            if v > maxv: maxv = v
        area = (maxu - minu) * (maxv - minv)
        if area < best_area:
            best_area = area
            best_a = a
    return best_a


def rot_dpan_dr(ex, ey, r, roll):
    ca, sa = math.cos(roll), math.sin(roll)
    wx = ex * ca + ey * sa
    wy = -ex * sa + ey * ca
    return -wx / (500.0 * r), wy / 468.0


def search_color(k1, color, hint_pan, hint_r, z_scan_base=0.72, cur_j=None):
    cands = [(hint_pan, hint_r), (0.0, 1.22), (0.42, 1.22), (-0.42, 1.22), (0.70, 1.20), (-0.70, 1.20)]
    for p_c, r_c in cands:
        res = move_exact(k1, p_c, r_c, z_scan_base + z_comp(r_c), roll=0.0, cur_j=cur_j)
        if not res:
            continue
        pa, ra, za, cur_j, _ = res
        bs = k1.find_color(color).get("blobs", [])
        if bs and bs[0]["pixels"] >= 400:
            b = bs[0]
            cx, cy = target_xy(ra)
            dp, dr = rot_dpan_dr(cx - b["x"], cy - b["y"], ra, 0.0)
            return max(-0.90, min(0.90, pa + dp * 1.15)), max(0.92, min(1.52, ra + dr * 1.15)), cur_j
    return None


def center_and_align(k1, color, init_pan, init_r, z_base=0.55, cur_j=None):
    if cur_j is None:
        _, cur_j, _, _, _ = get_obs(k1)
    pan, r = init_pan, init_r
    cur_pan = cur_j["shoulder_pan"]
    _, cur_z = fk(cur_j["shoulder_lift"], cur_j["elbow_flex"])
    tgt_z = z_base + z_comp(r)
    if abs(pan - cur_pan) > 0.14 and cur_z > tgt_z + 0.06:
        z_hi = max(cur_z, 0.76 + z_comp(r))
        res_hi = move_exact(k1, pan, r, z_hi, roll=0.0, cur_j=cur_j)
        if res_hi:
            pa_h, ra_h, _, cur_j, _ = res_hi
            bs_h = k1.find_color(color).get("blobs", [])
            if bs_h and bs_h[0]["pixels"] >= 400:
                bh = bs_h[0]
                cx_h, cy_h = target_xy(ra_h)
                dp_h, dr_h = rot_dpan_dr(cx_h - bh["x"], (cy_h - 42.0) - bh["y"], ra_h, 0.0)
                pan = max(-0.92, min(0.92, pa_h + dp_h * 1.30))
                r = max(0.90, min(1.54, ra_h + dr_h * 1.30))

    b = None
    pa, ra = pan, r
    for it in range(3):
        res = move_exact(k1, pan, r, z_base + z_comp(r), roll=0.0, cur_j=cur_j)
        if not res:
            return None
        pa, ra, za, cur_j, _ = res
        bs = k1.find_color(color).get("blobs", [])
        if not bs or bs[0]["pixels"] < 500:
            found = search_color(k1, color, pa, ra, z_scan_base=max(0.72, z_base + 0.15), cur_j=cur_j)
            if not found:
                return None
            pan, r, cur_j = found
            continue
        b = bs[0]
        cx, cy = target_xy(ra)
        ex, ey = cx - b["x"], cy - b["y"]
        if abs(ex) < 12.0 and abs(ey) < 12.0 and it == 0:
            break
        if abs(ex) < 3.0 and abs(ey) < 3.0:
            break
        dp, dr = rot_dpan_dr(ex, ey, ra, 0.0)
        pan = max(-0.92, min(0.92, pa + dp))
        r = max(0.90, min(1.54, ra + dr))
    if b is None:
        return None
    ang = estimate_angle(k1, color, b)
    roll = max(-1.45, min(1.45, -ang))
    pan = max(-0.92, min(0.92, pa - (0.085 / ra) * math.sin(roll)))
    r = max(0.90, min(1.54, ra - 0.085 * (1.0 - math.cos(roll))))
    for it in range(3):
        res = move_exact(k1, pan, r, z_base + z_comp(r), roll=roll, cur_j=cur_j)
        if not res:
            return None
        pa, ra, za, cur_j, _ = res
        bs = k1.find_color(color).get("blobs", [])
        if not bs or bs[0]["pixels"] < 500:
            return None
        b = bs[0]
        if it == 0:
            w = max(1, b["right"] - b["left"])
            h = max(1, b["bottom"] - b["top"])
            if b["pixels"] / float(w * h) < 0.72:
                ang_res = estimate_angle(k1, color, b)
                if abs(ang_res) > 0.08:
                    roll = max(-1.45, min(1.45, cur_j["gripper_roll"] - ang_res))
        cx, cy = target_xy(ra)
        ex, ey = cx - b["x"], cy - b["y"]
        if abs(ex) < 2.5 and abs(ey) < 2.5 and abs(roll - cur_j["gripper_roll"]) < 0.06:
            break
        dp, dr = rot_dpan_dr(ex, ey, ra, cur_j["gripper_roll"])
        pan = max(-0.92, min(0.92, pa + dp))
        r = max(0.90, min(1.54, ra + dr))
    return pa, ra, cur_j["gripper_roll"], b, cur_j


def pick_block(k1, color, init_pan, init_r, block_level=0, z_lift_base=0.74, cur_j=None):
    z_align_base = 0.55 + block_level * DZ_BLOCK
    z_grasp_base = Z_GRASP + block_level * DZ_BLOCK
    for attempt in range(2):
        res = center_and_align(k1, color, init_pan, init_r, z_base=z_align_base, cur_j=cur_j)
        if not res:
            k1.set_gripper(1.0, settle=0.4)
            return False, None, cur_j
        pan, r, roll, _, cur_j = res
        if k1.observe()["gripper_measured"] < -0.005:
            k1.set_gripper(1.0, settle=0.4)
        res_g = move_exact(k1, pan, r, z_grasp_base + z_comp(r), roll=roll, cur_j=cur_j, verify_tol=0.015)
        if not res_g:
            k1.set_gripper(1.0, settle=0.4)
            return False, None, cur_j
        _, _, _, cur_j, _ = res_g
        k1.set_gripper(0.0, settle=0.75)
        gm1 = k1.observe()["gripper_measured"]
        if not (-0.025 <= gm1 <= -0.009):
            k1.set_gripper(1.0, settle=0.45)
            res_u = move_exact(k1, pan, r, z_align_base + z_comp(r), roll=0.0, cur_j=cur_j)
            if res_u:
                cur_j = res_u[3]
            init_pan, init_r = pan, r
            continue
        res_l = move_exact(k1, pan, r, z_lift_base + z_comp(r), roll=roll, cur_j=cur_j, holding=True)
        if not res_l:
            k1.set_gripper(1.0, settle=0.4)
            return False, None, cur_j
        _, _, _, cur_j, o_l = res_l
        if -0.025 <= o_l["gripper_measured"] <= -0.009:
            return True, (pan, r, roll), cur_j
        k1.set_gripper(1.0, settle=0.45)
        init_pan, init_r = pan, r
    k1.set_gripper(1.0, settle=0.4)
    return False, None, cur_j


def boxes_touch(a, b, margin=8):
    return not (
        a["right"] + margin < b["left"]
        or b["right"] + margin < a["left"]
        or a["bottom"] + margin < b["top"]
        or b["bottom"] + margin < a["top"]
    )


def check_v2(k1, bt_pan, bt_r, pan_off, cur_j):
    v2_pan = max(-0.92, min(0.92, bt_pan + pan_off))
    v2_r = max(0.96, min(1.48, bt_r - 0.12))
    res = move_exact(k1, v2_pan, v2_r, 0.95 + z_comp(v2_r), roll=0.0, cur_j=cur_j)
    if not res:
        return "fail", "V2 move failed", cur_j
    pa, ra, za, cur_j, o = res
    k1.wait(0.7)
    o = k1.observe()
    if o["gripper_measured"] < -0.005:
        return "fail", f"V2: gripper not open ({o['gripper_measured']:.4f})", cur_j
    if abs(pa - bt_pan) < 0.28:
        return "fail", f"V2: gripper not clear (|dpan|={abs(pa - bt_pan):.2f})", cur_j

    r_b = (k1.find_color("red").get("blobs") or [None])[0]
    b_b = (k1.find_color("blue").get("blobs") or [None])[0]
    g_b = (k1.find_color("green").get("blobs") or [None])[0]
    if not (r_b and b_b and g_b):
        return "fail", f"V2: missing blobs (r={bool(r_b)},b={bool(b_b)},g={bool(g_b)})", cur_j

    for name, bl in (("red", r_b), ("blue", b_b), ("green", g_b)):
        if bl["left"] <= 3 or bl["right"] >= 637 or bl["top"] <= 3 or bl["bottom"] >= 477:
            return "clipped", f"V2: {name} clipped at frame edge", cur_j

    fails = []
    border = []
    if r_b["pixels"] < 7000:
        fails.append(f"V2: red too small ({r_b['pixels']})")
    if r_b["pixels"] < 1.9 * b_b["pixels"]:
        fails.append(f"V2: red/blue ratio low ({r_b['pixels']}/{b_b['pixels']})")
    if r_b["pixels"] < 1.9 * g_b["pixels"]:
        fails.append(f"V2: red/green ratio low ({r_b['pixels']}/{g_b['pixels']})")
    if not (700 <= b_b["pixels"] <= 4200):
        fails.append(f"V2: blue size abnormal ({b_b['pixels']})")
    if g_b["pixels"] > 3800:
        fails.append(f"V2: green too exposed ({g_b['pixels']})")
    elif g_b["pixels"] > 3200:
        border.append(f"V2: green exposure borderline ({g_b['pixels']})")
    if g_b["pixels"] < 600:
        fails.append(f"V2: green too small ({g_b['pixels']})")

    if not (g_b["y"] + 12.0 <= b_b["y"] and b_b["y"] + 28.0 <= r_b["y"]):
        fails.append(f"V2: y-order bad (g={g_b['y']:.0f},b={b_b['y']:.0f},r={r_b['y']:.0f})")
    if pan_off < 0:
        if not (r_b["x"] >= b_b["x"] + 15.0 and r_b["x"] >= g_b["x"] + 20.0):
            fails.append(f"V2: x-perspective bad (g={g_b['x']:.0f},b={b_b['x']:.0f},r={r_b['x']:.0f})")
    else:
        if not (r_b["x"] <= b_b["x"] - 15.0 and r_b["x"] <= g_b["x"] - 20.0):
            fails.append(f"V2: x-perspective bad (g={g_b['x']:.0f},b={b_b['x']:.0f},r={r_b['x']:.0f})")

    if not boxes_touch(g_b, b_b, 8):
        fails.append("V2: green and blue separated")
    if not boxes_touch(b_b, r_b, 8):
        fails.append("V2: blue and red separated")

    ev = f"V2(r={r_b['pixels']}@({r_b['x']:.0f},{r_b['y']:.0f}),b={b_b['pixels']}@({b_b['x']:.0f},{b_b['y']:.0f}),g={g_b['pixels']}@({g_b['x']:.0f},{g_b['y']:.0f}))"
    if fails:
        return "fail", "; ".join(fails) + " " + ev, cur_j
    if border:
        return "border", "; ".join(border) + " " + ev, cur_j
    return "pass", ev, cur_j


def verify_tower(k1, bt_pan, bt_r, g_roll, cur_j):
    o = k1.observe()
    v1_fails = []
    v1_border = []
    if o["gripper_measured"] < -0.005:
        v1_fails.append(f"V1: gripper not open ({o['gripper_measured']:.4f})")
    r1 = (k1.find_color("red").get("blobs") or [None])[0]
    b1 = (k1.find_color("blue").get("blobs") or [None])[0]
    g1 = (k1.find_color("green").get("blobs") or [None])[0]

    if not r1:
        v1_fails.append("V1: red missing")
    else:
        if r1["pixels"] < 7000:
            v1_fails.append(f"V1: red too small ({r1['pixels']}, not 3-block height)")
        if not (220 <= r1["x"] <= 355 and 215 <= r1["y"] <= 335):
            v1_fails.append(f"V1: red off-center ({r1['x']:.0f},{r1['y']:.0f})")
    if not b1:
        v1_fails.append("V1: blue missing")
    elif r1:
        if abs(b1["x"] - r1["x"]) > 24.0:
            v1_fails.append(f"V1: blue x misaligned ({b1['x']:.0f} vs {r1['x']:.0f})")
        dy_rb = r1["y"] - b1["y"]
        if not (42.0 <= dy_rb <= 85.0):
            v1_fails.append(f"V1: r-b y-offset bad ({dy_rb:.1f})")
        if not (650 <= b1["pixels"] <= 3400):
            v1_fails.append(f"V1: blue size abnormal ({b1['pixels']})")
        if b1["left"] < r1["left"] - 20 or b1["right"] > r1["right"] + 20:
            v1_fails.append("V1: blue overhangs red horizontally")
        if not boxes_touch(b1, r1, 6):
            v1_fails.append("V1: blue not touching red")
    if not g1:
        v1_fails.append("V1: green missing")
    elif r1 and b1:
        if abs(g1["x"] - b1["x"]) > 24.0 or abs(g1["x"] - r1["x"]) > 30.0:
            v1_fails.append(f"V1: green x misaligned ({g1['x']:.0f} vs {b1['x']:.0f})")
        dy_bg = b1["y"] - g1["y"]
        if not (12.0 <= dy_bg <= 45.0):
            v1_fails.append(f"V1: b-g y-offset bad ({dy_bg:.1f})")
        if g1["pixels"] > 3000:
            v1_fails.append(f"V1: green too exposed ({g1['pixels']})")
        elif g1["pixels"] > 2400:
            v1_border.append(f"V1: green exposure borderline ({g1['pixels']})")
        if g1["pixels"] < 450:
            v1_fails.append(f"V1: green too small ({g1['pixels']})")
        if g1["left"] < b1["left"] - 20 or g1["right"] > b1["right"] + 20:
            v1_fails.append("V1: green overhangs blue horizontally")
        if not boxes_touch(g1, b1, 6):
            v1_fails.append("V1: green not touching blue")

    v1_ev = f"V1(r={r1['pixels'] if r1 else 0},b={b1['pixels'] if b1 else 0},g={g1['pixels'] if g1 else 0})"

    pan_off = -0.37 if bt_pan >= -0.10 else 0.37
    st2, ev2, cur_j = check_v2(k1, bt_pan, bt_r, pan_off, cur_j)
    if st2 == "clipped":
        alt_off = -0.30 if pan_off < 0 else 0.30
        st2, ev2, cur_j = check_v2(k1, bt_pan, bt_r, alt_off, cur_j)

    if not v1_fails and not v1_border and st2 == "pass":
        return True, f"{v1_ev} & {ev2}", cur_j
    if not v1_fails and st2 in ("pass", "border"):
        return None, f"Borderline: {'; '.join(v1_border)} | {v1_ev} & {ev2}", cur_j
    if not v1_fails and st2 == "clipped":
        return None, f"V2 clipped: {v1_ev} & {ev2}", cur_j
    return False, "; ".join(v1_fails) + (f" | {ev2}" if st2 != "pass" else f" | {v1_ev}"), cur_j


def get_init_guesses(k1):
    init = {}
    for c in ("green", "blue", "red"):
        bs = k1.find_color(c).get("blobs", [])
        if bs and bs[0]["pixels"] >= 400:
            b = bs[0]
            init[c] = (
                max(-0.85, min(0.85, (b["x"] - 290.0) * 0.0019)),
                max(0.95, min(1.50, 1.25 + (220.0 - b["y"]) * 0.0022)),
            )
        else:
            init[c] = (0.42 if c == "green" else (-0.42 if c == "blue" else 0.0), 1.22)
    return init


def build_once(k1):
    o = k1.observe()
    cur_j = o["joints"]
    if o["gripper_measured"] < -0.005:
        k1.set_gripper(1.0, settle=0.45)
    init = get_init_guesses(k1)

    k1.note("Locating and aligning green base block")
    g = center_and_align(k1, "green", init["green"][0], init["green"][1], z_base=0.55, cur_j=cur_j)
    if not g:
        return False, "green block not found", cur_j
    g_pan, g_r, g_roll, _, cur_j = g

    bt_pan, bt_r = g_pan, g_r
    blue_ok = False
    blue_elevated = False
    b_hint = init["blue"]
    for b_try in range(2):
        if b_try > 0 and not blue_elevated:
            k1.note("Re-locating green before retrying blue")
            g2 = center_and_align(k1, "green", g_pan, g_r, z_base=0.55, cur_j=cur_j)
            if g2:
                g_pan, g_r, g_roll, _, cur_j = g2
        k1.note("Picking blue block")
        ok_b, _, cur_j = pick_block(
            k1, "blue", b_hint[0], b_hint[1],
            block_level=1 if blue_elevated else 0,
            z_lift_base=0.74, cur_j=cur_j,
        )
        if not ok_b:
            return False, "failed to pick blue block", cur_j
        k1.note("Placing blue onto green")
        res = move_exact(k1, g_pan, g_r, 0.74 + z_comp(g_r), roll=g_roll, cur_j=cur_j, holding=True)
        if not res:
            k1.set_gripper(1.0, settle=0.4)
            return False, "failed moving blue above green", cur_j
        cur_j = res[3]
        res = move_exact(k1, g_pan, g_r, Z_GRASP + DZ_BLOCK + 0.016 + z_comp(g_r), roll=g_roll, cur_j=cur_j, holding=True, verify_tol=0.014)
        if not res:
            k1.set_gripper(1.0, settle=0.4)
            return False, "failed lowering blue onto green", cur_j
        cur_j = res[3]
        k1.set_gripper(1.0, settle=0.55)
        res = move_exact(k1, g_pan, g_r, 0.71 + z_comp(g_r), roll=g_roll, cur_j=cur_j)
        if not res:
            return False, "failed lifting after blue placement", cur_j
        pa, ra, za, cur_j, _ = res
        b_top = (k1.find_color("blue").get("blobs") or [None])[0]
        g_vis = (k1.find_color("green").get("blobs") or [None])[0]
        cx_g, cy_g = target_xy(ra)
        if b_top and b_top["pixels"] >= 7800:
            ex, ey = cx_g - b_top["x"], cy_g - b_top["y"]
            g_px = g_vis["pixels"] if g_vis else 0
            if abs(ex) < 22.0 and abs(ey) < 22.0 and g_px <= 3600:
                dp, dr = rot_dpan_dr(ex, ey, ra, cur_j["gripper_roll"])
                bt_pan = max(-0.92, min(0.92, pa + dp))
                bt_r = max(0.90, min(1.54, ra + dr))
                blue_ok = True
                break
            blue_elevated = True
            b_hint = (pa, ra)
        else:
            blue_elevated = False
            b_hint = (pa, ra)
    if not blue_ok:
        return False, "blue did not stay centered on green", cur_j

    r_hint = init["red"]
    for r_try in range(2):
        k1.note("Picking red block")
        ok_r, _, cur_j = pick_block(
            k1, "red", r_hint[0], r_hint[1],
            block_level=0, z_lift_base=0.88, cur_j=cur_j,
        )
        if not ok_r:
            return False, "failed to pick red block", cur_j
        k1.note("Placing red onto blue")
        res = move_exact(k1, bt_pan, bt_r, 0.88 + z_comp(bt_r), roll=g_roll, cur_j=cur_j, holding=True)
        if not res:
            k1.set_gripper(1.0, settle=0.4)
            return False, "failed moving red above tower", cur_j
        cur_j = res[3]
        res = move_exact(k1, bt_pan, bt_r, Z_GRASP + 2 * DZ_BLOCK + 0.016 + z_comp(bt_r), roll=g_roll, cur_j=cur_j, holding=True, verify_tol=0.014)
        if not res:
            k1.set_gripper(1.0, settle=0.4)
            return False, "failed lowering red onto blue", cur_j
        cur_j = res[3]
        k1.set_gripper(1.0, settle=0.55)
        res = move_exact(k1, bt_pan, bt_r, 0.94 + z_comp(bt_r), roll=g_roll, cur_j=cur_j)
        if not res:
            return False, "failed retracting above tower", cur_j
        cur_j = res[3]
        k1.wait(0.6)

        k1.note("Verifying tower from top-down and oblique viewpoints")
        verdict, ev, cur_j = verify_tower(k1, bt_pan, bt_r, g_roll, cur_j)
        if verdict is True:
            return True, ev, cur_j
        steps_left = k1.observe()["steps_left"]
        if verdict is None or steps_left < 28 or r_try > 0:
            return verdict, ev, cur_j
        res_c = move_exact(k1, bt_pan, bt_r, 0.71 + z_comp(bt_r), roll=g_roll, cur_j=cur_j)
        if not res_c:
            return verdict, ev, cur_j
        pa, ra, _, cur_j, _ = res_c
        b_chk = (k1.find_color("blue").get("blobs") or [None])[0]
        cx_g, cy_g = target_xy(ra)
        if b_chk and b_chk["pixels"] >= 7800 and abs(cx_g - b_chk["x"]) < 25.0 and abs(cy_g - b_chk["y"]) < 25.0:
            dp, dr = rot_dpan_dr(cx_g - b_chk["x"], cy_g - b_chk["y"], ra, cur_j["gripper_roll"])
            bt_pan, bt_r = pa + dp, ra + dr
            k1.note("Blue still on green; retrying red placement")
            continue
        return verdict, ev, cur_j

    return False, "red placement retries exhausted", cur_j


def run(k1):
    verdict, ev, _ = build_once(k1)
    if verdict is True:
        return {"task_done": True, "evidence": ev}
    steps_left = k1.observe()["steps_left"]
    if verdict is False and steps_left >= 42:
        k1.note("First build attempt failed; retrying full build from overview")
        k1.go_pose("overview")
        verdict2, ev2, _ = build_once(k1)
        return {"task_done": verdict2, "evidence": ev2}
    return {"task_done": verdict, "evidence": ev}
