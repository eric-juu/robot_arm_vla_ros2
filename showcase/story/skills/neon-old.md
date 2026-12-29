---
name: build-gbr-tower
description: Build a 3-block tower (green bottom, blue middle, red top), release,
  retract away, and verify from two camera viewpoints.
---

# Build Green-Blue-Red Block Tower

Call `run_skill("build-gbr-tower")` to execute the full pick-and-stack routine and dual-view verification. Do not improvise manual moves before running the skill.

## Arm & Camera Calibration Notes (Measured)
- **Vertical 2-link IK:** `r = -0.904*sin(shoulder_lift) + cos(shoulder_lift + elbow_flex)`, `z = 0.904*cos(shoulder_lift) + sin(shoulder_lift + elbow_flex)`, with wrist vertical `shoulder_lift + elbow_flex + wrist_flex = -pi/2` (`wrist_flex` clamped to `[-1.56, 1.56]`).
- **Closed-loop exact positioning (`exact=True`):** Because `move_joints` can stop up to ~0.045 rad short after large pan/reach moves, both hover alignment and grasp/placement moves check measured `(pan, r, z)` and apply a corrective step when residual exceeds tolerance.
- **Directions:** Increasing `shoulder_pan` moves the gripper right (blobs shift left, `-x`). Increasing `r` moves forward (blobs shift down, `+y`).
- **Gripper feedback:** Fully open `gripper_measured ≈ 0.0`, closed empty `≈ -0.034`, holding a block `≈ -0.013` to `-0.019`.
- **45-degree rotated blocks:** When a block's bounding-box fill ratio is `< 0.65` or a grasp slips on lift, rotating `gripper_roll = ±0.785 rad` aligns the jaws with flat faces; straightening `gripper_roll = 0.0` at hover squares the block for stacking.
- **Stack heights:** Table grasp `z = 0.348`, one block height `dz = 0.157`. Place blue at `0.520`, re-center on blue at level 1 (`z = 0.72`) requiring strict alignment (`|dpan| < 0.055, |dr| < 0.045`) with automatic re-pick if off-center, place red at `0.677`, lift to `0.96`.

## Self-Verification & What To Do Next
The program waits 0.8s after releasing the red block and lifting away, then checks two independent viewpoints:
1. **View 1 (top-down directly above the tower):** Verifies `gripper_measured > -0.005` (open), red blob is large (`>= 7500 px`, proving 3-block height) and centered near `(293, 238..305)`, with blue (`600..4800 px`) and green (`<= 3150 px`, `b_y - g_y <= 52`) aligned directly behind red. (If green exposure is `> 3600 px`, blue is off-center from green and fails; `3150..3600 px` returns `None` rather than risking a false positive.)
2. **View 2 (oblique offset-pan view, gripper retracted away):** Verifies all three blocks are visible with touching bounding boxes in strict 3D perspective order (green -> blue -> red radiating outward and downward from the camera, red larger than blue, and green exposure `<= 3650 px`).

### Handling the returned result
- **`task_done: True`:** Inspect the returned final camera frame (`V2`). Confirm visually that green is at the bottom, blue is centered on green (not overhanging with green's whole top face exposed), red is on blue, and the gripper is open and clear. If confirmed, call `done(success=True, summary=...)`.
- **`task_done: None` (uncertain):** Inspect the returned camera frame and `evidence`. Check carefully whether blue is truly centered on green or overhanging/leaning. Move `shoulder_pan` slightly (or `go_pose("overview")`) if needed for a clearer angle. Call `done(success=True, ...)` **only** if the fresh frame clearly shows all three blocks solidly stacked in Green-Blue-Red order with the gripper open and clear; otherwise call `done(success=False, ...)`.
- **`task_done: False`:** Inspect the final frame and `evidence` to see what went wrong.
  - If enough steps remain (`steps_left >= 45`) and the blocks are accessible on the table, you may call `run_skill("build-gbr-tower")` one more time.
  - If the task cannot be completed or verified within the remaining step budget, call `done(success=False, summary=...)` explaining what happened. Never claim success without fresh visual verification.
