def run(k1):
    def settle(s=2.0):
        k1.wait(s)
        return k1.observe()

    def joints(obs):
        return obs.get("joints", {}) if isinstance(obs, dict) else {}

    ABOVE_BOX_PAN = 1.096
    GRASP_LIFT = -0.637
    MIN_LIFT_CLEARANCE = 0.12  # rad above grasp lift; -0.473 (0.164) was clear of the table

    k1.note("pen-to-box: going to overview")
    k1.go_pose("overview")
    k1.set_gripper(1.0)
    settle()

    # Approach in small steps (fixed values that worked 2026-11-23)
    path = [
        [0.145, -0.232, -0.087, 0.0, -1.267, 0.0],
        [0.145, -0.367, -0.087, 0.0, -1.267, 0.0],
        [0.185, -0.367, 0.023, 0.0, -1.267, 0.0],
        [0.185, -0.49, 0.023, 0.0, -1.265, 0.0],
        [0.185, -0.59, 0.023, 0.0, -1.265, 0.0],
        [0.185, -0.59, 0.082, 0.0, -1.265, 0.0],
        [0.185, -0.637, 0.082, 0.0, -1.265, 0.0],
    ]
    k1.note("pen-to-box: approaching the pen")
    for p in path:
        k1.move_joints(p)
        settle(1.5)

    k1.note("pen-to-box: closing gripper")
    k1.set_gripper(0.0)
    obs = settle()
    g = obs.get("gripper_measured", 0.0) if isinstance(obs, dict) else 0.0
    if not (-0.034 < g < -0.02):
        k1.note("pen-to-box: grasp check failed, gripper_measured=%s" % g)
        k1.set_gripper(1.0)
        k1.go_pose("overview")
        return {"ok": False, "reason": "grasp", "gripper_measured": g}

    k1.note("pen-to-box: lifting")
    k1.move_joints({"shoulder_lift": -0.52})  # may report not_reached under load
    settle(1.5)
    k1.move_joints({"shoulder_lift": -0.414})
    obs = settle()
    sl = joints(obs).get("shoulder_lift", -1.0)
    if sl < -0.44:
        # Sag under load (~0.06 rad seen): one corrective command, not repeated.
        k1.note("pen-to-box: lift sagged to %.3f, correcting once" % sl)
        k1.move_joints({"shoulder_lift": -0.38})
        obs = settle(2.5)
        sl = joints(obs).get("shoulder_lift", -1.0)
    if sl - GRASP_LIFT < MIN_LIFT_CLEARANCE:
        k1.note("pen-to-box: lift only reached %.3f; keeping gripper closed, going to overview" % sl)
        k1.go_pose("overview")
        settle()
        return {"ok": False, "reason": "lift", "shoulder_lift": sl}

    k1.note("pen-to-box: going to above_box")
    k1.go_pose("above_box")
    obs = settle()
    pan = joints(obs).get("shoulder_pan", 0.0)
    if abs(pan - ABOVE_BOX_PAN) > 0.05:
        k1.note("pen-to-box: shoulder_pan %.3f not within 0.05 of above_box; keeping pen" % pan)
        k1.go_pose("overview")
        settle()
        return {"ok": False, "reason": "pan", "shoulder_pan": pan}
    g = obs.get("gripper_measured", 0.0)
    if not (-0.034 < g < -0.02):
        k1.note("pen-to-box: pen lost before box, gripper_measured=%s" % g)
        return {"ok": False, "reason": "lost", "gripper_measured": g}

    k1.note("pen-to-box: opening gripper over box")
    k1.set_gripper(1.0)
    settle()
    k1.go_pose("overview")
    settle()
    k1.note("pen-to-box: done (check the box visually)")
    return {"ok": True}
