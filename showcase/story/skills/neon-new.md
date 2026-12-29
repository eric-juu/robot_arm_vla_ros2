---
name: build-gbr-tower
description: Build a 3-block tower (green bottom, blue middle, red top) with exact
  feedforward positioning, reach-flat height compensation, angle-aligned grasping/stacking,
  safe high-z transit, and dual-view verification.
---

# Build Green-Blue-Red Block Tower

Call `run_skill("build-gbr-tower")` directly as your first action after confirming `motors_ready: true`. Do not improvise manual moves before running the skill. A normal run completes and verifies the entire tower in ~27–28 motion steps (leaving ~92 of 120 steps available for automatic or manual recovery).

## Measured Arm & Camera Physics
- **Directional friction/gravity feedforward:** `shoulder_lift` has ~0.039 rad upward / 0.001 rad downward offset, and `elbow_flex` has ~0.031 rad upward / -0.010 rad downward offset (plus +0.003/+0.004 rad when holding a block). Compensating directionally reaches targets within ~0.002 rad in a single `move_joints` call after settling (`wait` proportional to `|delta_pan|`).
- **Reach-flat height compensation (`z_comp`):** In the nominal 2-link model (`L1=0.904, L2=1.0`), physical height drops with reach `r` by `-0.29*(r - 1.20)`. Adding `z_comp(r) = 0.29*(r - 1.20)` to all grasp, alignment, transit, and placement heights keeps physical clearance flat across the entire table (`px ≈ 9150 ± 1%`), with gripper center in camera coordinates `cx = 289.8`, `cy = 241.3 - 19.0*(r - 1.20)`.
- **Angle-aligned grasping & face-to-face stacking:** The wrist camera is rigidly attached to `gripper_roll` and offset by ~40 px from the roll axis. Measuring each block's orientation from `color_region` (minimum-area rotated bounding box), rotating `gripper_roll = -angle` with roll-circle feedforward `dpan = -(0.085/r)*sin(roll)`, `dr = -0.085*(1 - cos(roll))`, and re-centering in the rotated frame eliminates corner-pinch slips on ~45-degree rotated blocks and stacks all three blocks flush face-to-face at green's orientation.
- **Safe high-z horizontal transit:** When panning away from an elevated tower (`|dpan| > 0.14` and current `z` above target align height), the arm pans horizontally at high `z` (`>= 0.76 + z_comp(r)`) before descending, preventing diagonal sweeps from clipping the stacked blocks.
- **Gripper feedback:** Open `> -0.005`, holding a block `-0.025 .. -0.009` (typically `-0.018`), closed empty `≈ -0.034`.

## Self-Verification & Handling the Returned Result
After releasing the red block and lifting straight up to `z = 0.94 + z_comp(r)`, the program waits 0.6s and checks two independent viewpoints:
1. **View 1 (top-down at `z = 0.94 + z_comp(r)`, aligned to `g_roll`):** Verifies `gripper_measured > -0.005`, red `>= 7000 px` (proving 3-block height) centered in frame, blue (`650..3400 px`) and green (`450..2400 px`, `2400..3000` borderline) directly behind red (`|dx| <= 24 px`), strictly ordered `g.y < b.y < r.y` with touching bounding boxes and no horizontal overhang.
2. **View 2 (oblique retracted view at `bt_pan ± 0.37, r = bt_r - 0.12, z = 0.95 + z_comp(v2_r), roll = 0.0`):** Retracts high and away so the gripper never clips the tower, waits 0.7s, verifies gripper open and retracted (`|dpan| >= 0.28`), all three blocks unclipped with touching boxes, red `>= 7000 px` and `>= 1.9x` larger than both blue and green, strict 3D perspective `g.y < b.y < r.y` and radial `x` progression, and compact green exposure (`<= 3200 px`, `3200..3800` borderline).

### What to do with the result
- **`task_done: True`:** Inspect the returned final oblique camera frame (`V2`). Confirm visually that green is at the bottom, blue is centered on green, red is centered on blue, and the gripper is open and clear. If confirmed, call `done(success=True, summary=...)`.
- **`task_done: None` (uncertain/borderline):** Inspect the returned camera frame and `evidence`. Pan slightly (`move_joint_delta("shoulder_pan", ±0.15)`) or `go_pose("overview")` if needed for a second viewpoint. Call `done(success=True, ...)` **only** if fresh frames unmistakably show all three blocks centered in Green-Blue-Red vertical order with the gripper open and clear; otherwise call `done(success=False, ...)`.
- **`task_done: False`:** Inspect the final camera frame and `evidence`.
  - If `steps_left >= 35` and the blocks remain reachable on the table, you may call `go_pose("overview")` and `run_skill("build-gbr-tower")` one more time.
  - Otherwise, call `done(success=False, summary=...)` explaining what went wrong. Never claim success without fresh visual verification.
