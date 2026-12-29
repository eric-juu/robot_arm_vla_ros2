import math

def ik(r, h):
    d2 = r * r + h * h
    d = math.sqrt(d2)
    if d > 1.96 or d < 0.25:
        return None
    phi = math.atan2(h, r)
    gamma = math.acos(d / 2.0)
    sl = phi + gamma - math.pi / 2.0
    s = phi - gamma
    ef = s - sl
    wf = -math.pi / 2.0 - s
    return sl, ef, wf

def fk(j):
    sl = j["shoulder_lift"]
    ef = j["elbow_flex"]
    s = sl + ef
    r = -math.sin(sl) + math.cos(s)
    h = math.cos(sl) + math.sin(s)
    return r, h

def get_blob(k1, color, min_px=30):
    res = k1.find_color(color, min_px)
    blobs = res.get("blobs", []) if res.get("ok") else []
    return blobs[0] if blobs else None

def steps_left(k1):
    o = k1.observe()
    return o.get("steps_left", 0)

def move_rh(k1, pan, r, h, trim=True):
    r = max(0.70, min(1.58, r))
    sol = ik(r, h)
    if not sol:
        return False
    sl, ef, wf = sol
    pan = max(-0.98, min(0.98, pan))
    sl = max(-0.98, min(0.98, sl))
    ef = max(-1.38, min(1.38, ef))
    wf = max(-1.58, min(1.58, wf))
    res = k1.move_joints([pan, sl, ef, 0.0, wf, 0.0])
    if trim:
        j = k1.observe()["joints"]
        dsl = sl - j["shoulder_lift"]
        def_ = ef - j["elbow_flex"]
        if abs(dsl) > 0.015 or abs(def_) > 0.015:
            sl2 = max(-0.98, min(0.98, sl + dsl))
            ef2 = max(-1.38, min(1.38, ef + def_))
            wf2 = max(-1.58, min(1.58, -math.pi / 2.0 - (sl + ef)))
            k1.move_joints([pan, sl2, ef2, 0.0, wf2, 0.0])
    return res.get("ok", False)

def est_from_view(b, pan_cam, r_cam, y_ref=210.0):
    pan = pan_cam + (b["x"] - 295.0) / (460.0 * max(0.8, r_cam))
    r = r_cam - (b["y"] - y_ref) / 360.0
    return max(-0.92, min(0.92, pan)), max(0.82, min(1.50, r))

def locate_blocks(k1, needed=("red", "green", "blue")):
    k1.go_pose("overview")
    k1.set_gripper(1.0)
    j0 = k1.observe()["joints"]
    found = {}
    quality = {}
    for c in needed:
        b = get_blob(k1, c, 40)
        if b:
            found[c] = est_from_view(b, j0["shoulder_pan"], 1.30, y_ref=210.0)
            quality[c] = b["pixels"]
    missing = [c for c in needed if quality.get(c, 0) < 3000]
    if missing:
        for pan_scan in [-0.45, 0.0, 0.45]:
            if not missing:
                break
            move_rh(k1, pan_scan, 1.15, 0.92, trim=False)
            js = k1.observe()["joints"]
            rs, _ = fk(js)
            for c in list(missing):
                b = get_blob(k1, c, 40)
                if b and b["pixels"] > quality.get(c, 0):
                    found[c] = est_from_view(b, js["shoulder_pan"], rs, y_ref=160.0)
                    quality[c] = b["pixels"]
                    if quality[c] >= 3000:
                        missing.remove(c)
    return found

def servo_block(k1, color, h_servo=0.80, x_tgt=292.0, y_tgt=187.0, tol=3.5, steps=6, max_dpan=0.55, max_dr=0.40):
    j0 = k1.observe()["joints"]
    pan0 = j0["shoulder_pan"]
    r0, _ = fk(j0)
    for i in range(steps):
        j = k1.observe()["joints"]
        r, h = fk(j)
        pan = j["shoulder_pan"]
        b = get_blob(k1, color, 40)
        if not b:
            if i == 0 and h < 0.90:
                move_rh(k1, pan, r, 0.94, trim=False)
                b = get_blob(k1, color, 40)
                if b:
                    j = k1.observe()["joints"]
                    r, h = fk(j)
                    pan = j["shoulder_pan"]
                    npan = pan + max(-0.30, min(0.30, (b["x"] - x_tgt) / (460.0 * max(0.8, r))))
                    nr = r - max(-0.22, min(0.22, (b["y"] - 160.0) / 380.0))
                    move_rh(k1, npan, nr, h_servo, trim=True)
                    continue
            return None
        ex = b["x"] - x_tgt
        ey = b["y"] - y_tgt
        if abs(ex) < tol and abs(ey) < tol:
            return (pan, r, h, b)
        dpan = max(-0.32, min(0.32, ex / (520.0 * max(0.8, r))))
        dr = max(-0.22, min(0.22, -ey / 420.0))
        npan = max(pan0 - max_dpan, min(pan0 + max_dpan, pan + dpan))
        nr = max(r0 - max_dr, min(r0 + max_dr, r + dr))
        nr = max(0.78, min(1.54, nr))
        move_rh(k1, npan, nr, h_servo, trim=True)
    j = k1.observe()["joints"]
    r, h = fk(j)
    return (j["shoulder_pan"], r, h, get_blob(k1, color, 40))

def pick_block(k1, color, est_pan, est_r, h_lift=0.95):
    for attempt in range(3):
        k1.set_gripper(1.0)
        move_rh(k1, est_pan, est_r, 0.80, trim=True)
        res = servo_block(k1, color, h_servo=0.80, x_tgt=292.0, y_tgt=187.0, tol=3.5, steps=6)
        if not res or not res[3]:
            found = locate_blocks(k1, needed=(color,))
            if color not in found:
                return None
            est_pan, est_r = found[color]
            continue
        pan, r, _, _ = res
        move_rh(k1, pan, r, 0.45, trim=True)
        b = get_blob(k1, color, 40)
        if b:
            ex, ey = b["x"] - 285.0, b["y"] - 286.0
            if abs(ex) > 15 or abs(ey) > 18:
                est_pan = pan + ex / (650.0 * max(0.8, r))
                est_r = r - ey / 550.0
                continue
            elif abs(ex) > 5 or abs(ey) > 6:
                pan += ex / (700.0 * max(0.8, r))
                r -= ey / 600.0
                move_rh(k1, pan, r, 0.45, trim=True)
        k1.set_gripper(0.0)
        move_rh(k1, pan, r, h_lift, trim=False)
        o = k1.observe()
        gm = o["gripper_measured"]
        b_held = get_blob(k1, color, 40)
        held_ok = (-0.025 < gm < -0.004) and (b_held is not None) and (b_held["pixels"] > 5500) and (b_held["y"] > 230)
        if held_ok:
            return (pan, r)
        est_pan, est_r = pan, r
    return None

def boxes_near(a, b, pad=14):
    return (a["left"] <= b["right"] + pad and b["left"] <= a["right"] + pad and
            a["top"] <= b["bottom"] + pad and b["top"] <= a["bottom"] + pad)

def verify_tower(k1, pan_t, r_t):
    o0 = k1.observe()
    if o0["gripper_command"] < 0.9 or o0["gripper_measured"] < -0.005:
        return False, f"gripper not open (cmd={o0['gripper_command']:.2f}, meas={o0['gripper_measured']:.4f})", {}

    r_v = max(0.78, r_t - 0.18)
    h_v = 0.96
    pan_L = pan_t - 0.26
    pan_R = pan_t + 0.26
    if pan_R > 0.95:
        pan_R = 0.95
        pan_L = max(-0.95, pan_R - 0.50)
    elif pan_L < -0.95:
        pan_L = -0.95
        pan_R = min(0.95, pan_L + 0.50)

    move_rh(k1, pan_L, r_v, h_v, trim=True)
    jL = k1.observe()["joints"]
    bL = {c: get_blob(k1, c, 30) for c in ["red", "blue", "green"]}

    move_rh(k1, pan_R, r_v, h_v, trim=True)
    jR = k1.observe()["joints"]
    bR = {c: get_blob(k1, c, 30) for c in ["red", "blue", "green"]}

    dpan = jR["shoulder_pan"] - jL["shoulder_pan"]
    if dpan < 0.35:
        return None, f"stereo baseline too small ({dpan:.3f})", {}

    stats = {}
    for c in ["red", "blue", "green"]:
        if bL[c] and bR[c]:
            D = bL[c]["x"] - bR[c]["x"]
            if D >= 40.0:
                p_obj = jL["shoulder_pan"] + (bL[c]["x"] - 295.0) * dpan / D
                yavg = 0.5 * (bL[c]["y"] + bR[c]["y"])
                invZ = (yavg - 240.0) + D / dpan
                wavg = 0.5 * ((bL[c]["right"] - bL[c]["left"]) + (bR[c]["right"] - bR[c]["left"]))
                pxmin = min(bL[c]["pixels"], bR[c]["pixels"])
                stats[c] = {"D": D, "p": p_obj, "y": yavg, "invZ": invZ, "w": wavg, "pxmin": pxmin}

    missing = [c for c in ["red", "blue", "green"] if c not in stats]
    if missing:
        return False, f"blocks missing or invalid in stereo views: {missing}", stats

    r, b, g = stats["red"], stats["blue"], stats["green"]
    if min(r["D"], b["D"], g["D"]) < 80.0:
        return False, f"disparity too small D=({r['D']:.1f},{b['D']:.1f},{g['D']:.1f})", stats

    checks = [
        ("red_px", r["pxmin"] >= 9200, f"red_px={r['pxmin']}"),
        ("red_w", r["w"] >= 102.0, f"red_w={r['w']:.1f}"),
        ("blue_px", b["pxmin"] >= 350, f"blue_px={b['pxmin']}"),
        ("green_px", g["pxmin"] >= 300, f"green_px={g['pxmin']}"),
        ("D_rg", r["D"] > g["D"] + 62.0, f"D_r={r['D']:.1f},D_g={g['D']:.1f}"),
        ("D_rb", r["D"] > b["D"] + 18.0, f"D_r={r['D']:.1f},D_b={b['D']:.1f}"),
        ("D_bg", b["D"] > g["D"] - 15.0, f"D_b={b['D']:.1f},D_g={g['D']:.1f}"),
        ("invZ_rg", r["invZ"] > g["invZ"] + 195.0, f"invZ_r={r['invZ']:.1f},invZ_g={g['invZ']:.1f}"),
        ("invZ_rb", r["invZ"] > b["invZ"] + 90.0, f"invZ_r={r['invZ']:.1f},invZ_b={b['invZ']:.1f}"),
        ("invZ_bg", b["invZ"] > g["invZ"], f"invZ_b={b['invZ']:.1f},invZ_g={g['invZ']:.1f}"),
        ("pan_rb", abs(r["p"] - b["p"]) < 0.060, f"dp_rb={r['p']-b['p']:+.3f}"),
        ("pan_bg", abs(b["p"] - g["p"]) < 0.060, f"dp_bg={b['p']-g['p']:+.3f}"),
        ("pan_rg", abs(r["p"] - g["p"]) < 0.060, f"dp_rg={r['p']-g['p']:+.3f}"),
        ("y_rg", r["y"] > g["y"] + 20.0, f"y_r={r['y']:.1f},y_g={g['y']:.1f}"),
        ("y_rb", r["y"] > b["y"] + 8.0, f"y_r={r['y']:.1f},y_b={b['y']:.1f}"),
        ("touch_L_rb", boxes_near(bL["red"], bL["blue"]), "touch_L_rb"),
        ("touch_R_rb", boxes_near(bR["red"], bR["blue"]), "touch_R_rb"),
        ("touch_L_bg", boxes_near(bL["blue"], bL["green"]), "touch_L_bg"),
        ("touch_R_bg", boxes_near(bR["blue"], bR["green"]), "touch_R_bg"),
    ]
    failed = [msg for _, ok, msg in checks if not ok]
    ev = (f"stereo dpan={dpan:.2f} invZ=({r['invZ']:.0f}>{b['invZ']:.0f}>{g['invZ']:.0f}) "
          f"D=({r['D']:.0f},{b['D']:.0f},{g['D']:.0f}) "
          f"pan=({r['p']:.3f},{b['p']:.3f},{g['p']:.3f}) "
          f"y=({r['y']:.0f},{b['y']:.0f},{g['y']:.0f}) px=({r['pxmin']},{b['pxmin']},{g['pxmin']})")
    if not failed:
        return True, "VERIFIED: " + ev, stats
    red_clearly_high = (r["pxmin"] >= 8500 and r["invZ"] > g["invZ"] + 180.0 and
                        r["D"] > g["D"] + 55.0 and abs(r["p"] - g["p"]) < 0.07)
    if red_clearly_high:
        return None, "UNCERTAIN [" + "; ".join(failed) + "] " + ev, stats
    return False, "FAILED [" + "; ".join(failed) + "] " + ev, stats

def run(k1):
    k1.note("Locating green, blue, and red blocks")
    found = locate_blocks(k1)
    if not all(c in found for c in ["green", "blue", "red"]):
        return {"task_done": False, "evidence": f"could not locate all blocks: {list(found.keys())}"}

    k1.note("Centering over green base block")
    pg, rg = found["green"]
    move_rh(k1, pg, rg, 0.80, trim=True)
    res_g = servo_block(k1, "green", h_servo=0.80, x_tgt=292.0, y_tgt=187.0, tol=3.5, steps=6)
    if not res_g or not res_g[3]:
        return {"task_done": False, "evidence": "lost green block during centering"}
    pan_g, r_g = res_g[0], res_g[1]

    pan_t, r_t = pan_g, r_g
    blue_stacked = False
    for b_try in range(2):
        k1.note("Picking blue block")
        pb, rb = found["blue"]
        pk_b = pick_block(k1, "blue", pb, rb, h_lift=0.95)
        if not pk_b:
            return {"task_done": False, "evidence": "failed to pick blue block"}
        k1.note("Placing blue on green")
        move_rh(k1, pan_g, r_g, 0.96, trim=True)
        move_rh(k1, pan_g, r_g, 0.62, trim=True)
        k1.wait(0.2)
        k1.set_gripper(1.0)
        move_rh(k1, pan_g, r_g, 0.96, trim=True)
        bb = get_blob(k1, "blue", 40)
        if bb and bb["pixels"] > 5500 and abs(bb["x"] - 293.0) < 42 and abs(bb["y"] - 200.0) < 45:
            res_bt = servo_block(k1, "blue", h_servo=0.96, x_tgt=293.0, y_tgt=200.0, tol=4.5, steps=2, max_dpan=0.04, max_dr=0.04)
            if res_bt and res_bt[3]:
                pan_t, r_t = res_bt[0], res_bt[1]
            blue_stacked = True
            break
        if steps_left(k1) < 55:
            break
        found = locate_blocks(k1, needed=("green", "blue", "red"))
        if "green" not in found or "blue" not in found:
            break
        move_rh(k1, found["green"][0], found["green"][1], 0.80, trim=True)
        res_g = servo_block(k1, "green", h_servo=0.80, x_tgt=292.0, y_tgt=187.0, tol=3.5, steps=5)
        if res_g and res_g[3]:
            pan_g, r_g = res_g[0], res_g[1]
            pan_t, r_t = pan_g, r_g

    if not blue_stacked:
        return {"task_done": False, "evidence": "blue block did not land on green"}

    for r_try in range(2):
        k1.note("Picking red block")
        pr, rr = found["red"]
        pk_r = pick_block(k1, "red", pr, rr, h_lift=1.08)
        if not pk_r:
            return {"task_done": False, "evidence": "failed to pick red block"}
        k1.note("Placing red on blue")
        move_rh(k1, pan_t, r_t, 1.08, trim=True)
        move_rh(k1, pan_t, r_t, 0.78, trim=True)
        k1.wait(0.2)
        k1.set_gripper(1.0)
        move_rh(k1, pan_t, r_t, 0.98, trim=False)
        k1.wait(0.8)

        k1.note("Verifying tower with stereo views")
        ok, ev, stats = verify_tower(k1, pan_t, r_t)
        if ok is True or ok is None:
            return {"task_done": ok, "evidence": ev}
        blue_ok = ("blue" in stats and "green" in stats and
                   stats["blue"]["invZ"] > stats["green"]["invZ"] + 35 and
                   stats["blue"]["y"] > stats["green"]["y"] - 20 and
                   abs(stats["blue"]["p"] - stats["green"]["p"]) < 0.06)
        if r_try == 0 and blue_ok and steps_left(k1) >= 40:
            k1.note("Red fell off; retrying red")
            found_r = locate_blocks(k1, needed=("red",))
            if "red" in found_r:
                found["red"] = found_r["red"]
                continue
        return {"task_done": False, "evidence": ev}

    return {"task_done": False, "evidence": "exhausted retries"}
