---
name: stack-red-on-blue
description: Put the red block on top of the blue block, release it, move away and
  measure the result. Program; start it with run_skill.
---

# Stack the red block on the blue block

**Do this:** `observe` once (motors_ready must be true, gripper empty), then `run_skill("stack-red-on-blue")` straight away.
Don't spend motion steps first: the program uses about 25-33 of the 60 steps (it retries by itself only if 30 are left).
It starts from any pose, finds both blocks itself (it needs no saved pose), picks, places, backs off and checks.

## Reading the result
- `task_done: true`: after letting go and backing off, it saw the red block whole from 3 or more views, and the fit puts its
  underside one block height above the table, centred on the blue block. Look at the returned frame: red over blue,
  with blue only peeping out from under it, the fingers open and not touching. If the frame agrees, call `done(success=true)`.
- `task_done: false`: it measured that red is not on blue (or the grasp missed). If 30 or more steps are left and both
  blocks stand flat on the table, run the skill once more. Otherwise `done(success=false)`.
- `task_done: null`: it can't tell; the evidence says why. Look yourself: `move_joints` to
  {shoulder_pan: P, shoulder_lift: -0.03, elbow_flex: -0.10, wrist_roll: 0, wrist_flex: -1.40, gripper_roll: 0} with P = 0, -0.3 or 0.3
  until red is in the upper middle of the picture, then again with P changed by 0.15. On top of blue: red looks clearly bigger
  than a block on the table (side about 1.25 times), blue shows only as a strip along red's edge, and stays stuck to
  that edge in both views. Next to blue: a full bright blue top face is visible, or tan floor between them.
  Say success only if both views show it on top; if still unsure, `done(success=false)` and say you're not sure.
  If both blocks are flat on the table and 30+ steps are left, run the skill again. If red is still in the gripper, don't
  run it again (it opens the gripper first and would drop the block); lower it onto the table first.

## Facts measured (useful if you must move by hand)
- shoulder_pan + turns the arm clockwise seen from above (picture content moves left). shoulder_lift, elbow_flex, wrist_flex:
  negative = pitch down; the gripper points straight down when lift + elbow + flex = -1.57 (wrist_roll 0).
- Image up = away from the base. The closed fingertips are at about pixel (282, 230).
- The arm sags: shoulder_lift ends about 0.04 rad below the command. The program corrects for it. Wait 0.6 s after a move before
  measuring, the joints still settle.
- gripper_measured after closing: about -0.018 = holding a block, about -0.034 = closed on nothing, 0 = open.
- Unit of length in the program: block side = 0.040.
