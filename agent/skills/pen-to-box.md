---
name: pen-to-box
description: Pick the black Expo pen lying on white tape in front of 'overview' and
  drop it into the red box at 'above_box', with grasp and pan checks.
---

Verified on the real arm 2026-11-23 (3rd successful run of this pick; same values as pick-marker-to-box run 2).

Sequence [pan, lift, elbow, wrist_roll, wrist_flex, gripper_roll]:
- go_pose('overview'), open gripper. Pen at x≈230..345 depending on settle; centred near x≈300 at pan 0.145.
- Approach: lift -0.15, -0.15 -> -0.367; pan -> 0.185; elbow -> 0.023
- lift -> -0.49, -0.59; elbow -> 0.082; lift -> -0.637
- Grasp pose [0.185, -0.637, 0.082, 0, -1.265, 0]; set_gripper(0) -> gripper_measured -0.0305 (holding; -0.036 = empty)
- Lift toward shoulder_lift -0.414 (≈'marker_lifted'). Under load, lift sags and returns not_reached.
- go_pose('above_box'): measured shoulder_pan 1.0978 (pose target ≈1.096). Open -> pen falls in box. go_pose('overview').

## Change 2026-11-23 (draft after a failed test run)
Test run failed with reason "lift": the grasp was good (pen held), but after
commanding shoulder_lift -0.414 the arm settled at -0.473 with the pen, below the
old absolute check (> -0.46). The pen was well clear of the table (0.16 rad above the
grasp pose), so the check was too strict for the sag under load.
Fixes:
- After the -0.414 command, if lift is still short, send one corrective command to
  -0.38 (compensating the ~0.06 rad sag seen under load) and settle 2.5 s.
- The lift check is relative to the grasp pose: it passes if shoulder_lift is at least
  0.12 rad above the grasp lift (-0.637), i.e. > -0.517. The old fixed -0.46 rejected a good lift.
- On any failure after the grasp, the program goes to 'overview' with the gripper
  still CLOSED and returns, so it never drops the pen on the table. The operator decides what happens next.

Caveats:
- Motion tools return before motion ends; wait ~2 s before observe(). One observe right after go_pose('overview') showed a stale pan of 0.30.
- The program uses fixed joint values: it only works if the pen is in the same spot as in this run. If it fails, re-centre visually.
