---
name: pick-marker-to-box
description: Measured joint directions and the joint values that worked to pick an
  Expo marker standing in front of 'overview' and drop it in the box at 'above_box'.
---

Verified on the real arm twice on 2026-11-23 (2nd run: the marker lay on white tape in front of 'overview', pointing away and tilted slightly).

Joint directions (wrist camera, near overview):
- shoulder_pan + : the image moves LEFT (~25 px per 0.05 rad far away, ~70 px per 0.1 rad close up).
- wrist_flex + : the image moves DOWN (~20 px per 0.04 rad).
- shoulder_lift - : the gripper goes down and toward the target. shoulder_lift + raises it.
- elbow_flex + : the gripper goes forward and a little up. elbow_flex - pulls it back.
- Motion tools return before the move ends: wait(1.5 s), then observe().
- With a load, lifts report not_reached but still move about 0.1 rad per call. That is expected and does not mean the arm is blocked.

Run 2 sequence [pan, lift, elbow, wrist_roll, wrist_flex, gripper_roll]:
- overview, marker at x≈372 -> pan +0.15 (settled 0.143), centred near x≈300
- lift -0.15, -0.15 -> lift -0.367; marker end at y≈240
- pan +0.04 -> 0.187; elbow +0.13 -> 0.023
- lift -0.12, -0.10 -> -0.59; elbow +0.05 -> 0.082; lift -0.05 -> -0.637
- Grasp at [0.187, -0.637, 0.082, 0, -1.265, 0]; close -> gripper_measured -0.0305 (holding)
- Lift +0.15, +0.10 (both not_reached) -> lift -0.417 (same as 'marker_lifted', at least 5 cm)
- go_pose('above_box'), set_gripper(1.0): the marker falls into the red box. go_pose('overview').

Grasp check: gripper_measured about -0.036 means the gripper closed on nothing (failure). About -0.030 means it is holding the marker.
