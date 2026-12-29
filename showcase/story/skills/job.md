---
name: stack-three-blocks
description: Build a 3-block tower (green at bottom, blue in middle, red on top),
  release and move clear, and verify with 2-view stereo height & alignment checks.
status: accepted by rule, for the simulator only
tested:
  simulator: 20 of 20 new layouts, without AI, never a false done
  real arm: not yet
learned:
  job: 20261227-224851-b43a43
  by: antigravity:gemini-4-neon@high
---

# Stack Three Blocks (Green -> Blue -> Red)

Use `run_skill("stack-three-blocks")` to execute the full tested program. It locates all three blocks (with a high pan-sweep fallback if any block is occluded by the gripper fingers at `overview`), centers over the green base, picks and stacks blue on green, verifies and refines the blue top center, picks and stacks red on blue, lifts straight up and moves clear, waits 0.8 s for stability, and verifies the 3-block tower with two-view stereo triangulation.

## Unitree K1 Kinematics & Visual Calibration
- Normalized 2-link planar model (`L1 = L2 = 1.0`, vertical gripper `shoulder_lift + elbow_flex + wrist_flex = -pi/2`):
  - `r = -sin(sl) + cos(sl + ef)`
  - `h =  cos(sl) + sin(sl + ef)`
- `shoulder_lift` and `elbow_flex` have ~0.04 rad stopping deadband/sag (especially moving up), while `shoulder_pan` and `wrist_flex` track accurately. Always read measured joints with `observe()` and apply a 1-step integral trim when exact `(r, h)` matters.
- Wrist camera (640x480) pinch-point projection:
  - Table block viewed from `h = 0.80`: `(x = 292, y = 187)`.
  - Table block at grasp height `h = 0.45`: `(x = 285, y = 286)`.
  - Blue block on top of green viewed from `h = 0.96`: `(x = 293, y = 200)`.
  - Increasing `shoulder_pan` shifts blobs LEFT (`dx < 0`, gain `~520 * r` px/rad at `h = 0.80`).
  - Increasing `r` shifts blobs DOWN (`dy > 0`, gain `~420` px/unit_r at `h = 0.80`).
- Heights:
  - `h = 0.45`: grasp block on table.
  - `h = 0.62`: release blue onto green (1 block high).
  - `h = 0.78`: release red onto blue (2 blocks high).
  - `h = 0.96` / `1.08`: travel and clearance heights (`wrist_flex` limit is `[-1.6, 1.6]`).
- Grasp verification: empty closed gripper reads `gripper_measured ≈ -0.034`; holding a block reads `-0.025 < gripper_measured < -0.004` (varies with cube yaw: `-0.017` flat vs `-0.012` corner-to-corner) and shows a `> 5500 px` blob at `y > 230` after lifting.

## Result Verification (Two-View Stereo)
A single camera view can be fooled by a block lying on the table directly in front of the tower. To guarantee zero false positives:
1. Lift vertically to `h = 0.98`, wait `0.8 s`, and verify the gripper is genuinely open (`gripper_command >= 0.9`, `gripper_measured > -0.005`).
2. Capture two high, unobstructed views `V_L` (`pan_t - 0.26`) and `V_R` (`pan_t + 0.26`, shifted if near `±0.95` limits so `dpan >= 0.35`) at `r_v = max(0.78, r_t - 0.18), h_v = 0.96` (places the tower above the gripper fingers).
3. For each color visible in both views, compute disparity `D = x_L - x_R`, 3D azimuth `p = pan_L + (x_L - 295) * dpan / D`, mean image `y`, and 3D inverse depth `invZ = (y - 240) + D / dpan`.
4. Return `task_done: True` **only** if ALL of the following hold:
   - All three blocks are detected in both views with `D >= 80` (also proving no block is stuck in the gripper).
   - Red is physically 2 blocks above green: `red_px >= 9200` in both views, `red_w >= 102`, `D_r > D_g + 62`, `invZ_r > invZ_g + 195`.
   - Red is strictly above blue: `D_r > D_b + 18`, `invZ_r > invZ_b + 90`, `y_r > y_b + 8`, `y_r > y_g + 20`.
   - Blue is sandwiched between red and green: `blue_px >= 350`, `green_px >= 300`, `invZ_b > invZ_g`, `D_b > D_g - 15` (allows for red-occlusion centroid shift on blue), and bounding boxes touch (`pad = 14 px`) for both red-blue and blue-green in both `V_L` and `V_R`.
   - All three blocks share the same 3D azimuth (`|p_r - p_b| < 0.060`, `|p_b - p_g| < 0.060`, `|p_r - p_g| < 0.060`).
5. If red is clearly 2 blocks high above green (`red_px >= 8500`, `invZ_r > invZ_g + 180`, `D_r > D_g + 55`, `|p_r - p_g| < 0.07`) but a secondary check fails, return `task_done: None` (uncertain) rather than risking a false positive or smashing a standing tower. Otherwise return `task_done: False`.

## What to Do If the Skill Returns `False` or `None`
- Inspect the returned `evidence` string and observe from `overview` and/or `V_L` / `V_R` to see the current block configuration.
- If `task_done` is `None`: look closely at camera frames from two different pan angles (`V_L` and `V_R`) before deciding; do not claim `done(success=True)` unless all three blocks are unmistakably stacked green-blue-red and clear of the gripper.
- If `task_done` is `False` and enough motion steps remain: if blue is still squarely on green and only red fell onto the table (clear of the tower), pick red and place it at `(pan_t, r_t, h=0.78)`, lift clear, and re-verify with both stereo views. If blue also fell off green, restart from locating all three blocks or call `done(success=False)` if steps are insufficient.
