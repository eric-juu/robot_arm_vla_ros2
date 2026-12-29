---
name: stack-green-blue-red
description: Build the three-block tower (green at the bottom, blue on it, red on
  top), let go, back off and check it from two sides. Program does the whole task.
---

# Tower: green, blue, red

**Do this: `run_skill stack-green-blue-red`.** Don't improvise the moves first. The program finds the blocks from
4 camera views, puts blue on green, looks again, puts red on blue, backs off and checks the tower. It uses
about 55 of the 120 motion steps. It works from any arm pose with an empty gripper, and can continue a half-built tower
(blue already on green) or check a finished one (about 7 steps).

## What the result means
- `task_done: True`: measured from two sides after letting go: red's height is 2 blocks, it is above the tower axis,
  and all three colours are where a green/blue/red tower must show them. Look at the last frame, then call done(true).
- `task_done: False`: a block was measured on the table or in the wrong place. `None`: it can't tell.
  In both cases look at the frame. If the gripper holds nothing and at least 45 steps are left, run the skill once more
  (it starts from what it sees). If still not True, call done(false) and say what the evidence was.
- Never call done(true) on the moves alone.

## Checking by eye
After the run the camera looks at the tower at a slant, between the open fingers. A good tower shows
three colours touching each other in one column: **green at the top of the image, blue in the middle, red at the bottom, red largest**
(the camera looks back over the gripper, so the top of the tower is lower in the image).
Only red visible from straight above proves nothing. A blue or red block lying separately on the table means not done.

## Facts measured about the arm (for work by hand)
- Joint moves stop up to 0.05 rad short and settle about 0.4 s after the call returns. Wait, read the joints, command again with the error added.
- Positive shoulder_pan turns right (image contents move left). More negative wrist_flex looks further back towards the base
  (contents move up). shoulder_lift, elbow_flex and wrist_flex all pitch up when positive; the gripper points straight down when
  their sum is -1.57.
- gripper_measured: 0 open, -0.034 closed on nothing, about -0.018 holding a block.
- Good view of all blocks: pan 0, lift 0.2, elbow -0.05, wrist_roll 0, wrist_flex -1.5, gripper_roll 0.
- Don't use lift -0.6, elbow 0.5, wrist_flex -1.45: it hits the blocks.
