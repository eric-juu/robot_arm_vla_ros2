---
name: wrist-camera-calibration
description: Measured image directions for shoulder_pan and wrist_flex at the 'overview'
  pose, and a timing caveat for motion tools.
---

Measured 2026-11-23 at pose 'overview' (pan 0.0, lift -0.068, elbow -0.091, wrist_flex -1.267), target on the table ~1/2 image away:

- shoulder_pan +0.05 rad -> objects move LEFT in the image by ~25 px (640x480 frame). So to move a target left, increase pan.
- wrist_flex +0.04 rad -> objects move DOWN in the image by ~20 px. To bring a target down (toward the fingers), increase wrist_flex.
- Timing: move_joint_delta / move_joints return before the motion has finished (the returned joints and image are from before the move; residuals show the remaining error). Call wait(~2 s) and observe() before judging the result.
- At overview the open finger gap spans roughly x=160..400 px, with its centre near x~280.
