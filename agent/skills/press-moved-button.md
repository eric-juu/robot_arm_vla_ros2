---
name: press-moved-button
description: Press a button on the Sophia Lake when the board may have moved or turned. Go to above_<button>, then
  run_skill("press-moved-button"); it finds the board with the camera, corrects for the move, presses once
  and checks the board's lights.
type: routine
needs: [stylus, "saved poses overview and above_<button>", teach profile]
version: 2
status: approved
tested:
  simulator: 108 of 108 presses on retest layouts (rst and sw1; up to 20 mm and 20 degrees, light 50 to 150 %), without AI;
    `press` was right in all 162 runs, 54 of them made to miss. fpga_rst was only tried on 6 layouts
  with an AI: version 2 not yet. Version 1 pressed in 18 of 18 (seed 211, medium, 3 models), against 4 of 18 without
  real arm: not yet
---

## Problem
The saved poses are blind. The buttons are about 2 mm wide, so a board that moved a few millimetres makes them miss.
Correcting by eye, one joint at a time, isn't precise enough either.

## Use when
You must press a button that has a saved pose `above_<button>`, and the board is not exactly where it was, or you
can't be sure that it is.

## Don't use when
- Another board or other tools are on the bench, or something covers the board.
- The board is tilted, or stands higher or lower than usual.
- It moved more than about 30 mm or 30 degrees.

## Steps
1. `go_pose("above_rst")`, or the `above_` pose of the button you want. This is how the program knows which button.
2. `run_skill("press-moved-button")`, once. It takes about 20 seconds: it goes to `overview`, finds the board, looks at
   its lights from close by, presses, and looks at the lights again.
3. Read `returned`.

You don't need to read the program or to correct anything by hand.

## Check it worked
Trust `returned.press`. The program compares the lights before and after, closer than you can see them:
- `confirmed`: the lights changed as the button should make them. Done; don't press again.
- `missed`: they would have changed. The button was not pressed, so you may do steps 1 and 2 once more.
- `can't tell`: this button changes nothing visible now. Report that you pushed it and that it can't be confirmed.
  **Don't press again.** It's normal for `sw1` to `sw4` while no chip light is on (the chip isn't running), for `rst`
  when only its green light was on already, and for `fpga_rst`.
- `returned.moved_x_mm`, `moved_y_mm` and `turned_deg` say how far the board had moved; compare that with the picture.
- The top-level `ok` only means that the program ran. Look at `returned.ok`.

## Stop if
`returned.ok` is false. `returned.reason` says why.
- "the press missed": try once more. If that misses too, ask.
- "start from the saved pose" (nothing was pressed): do step 1, then run it again.
- "could not find the board" or "moved too far" (nothing was pressed): don't press blindly. Ask for the board to be put back.
- "something is in the way": ask; don't run it again.

## Known problems
- On the way up the stylus brushes the connector next to the button. The saved poses do that too.
- With slightly weaker or stronger motors and a stylus up to 0.5 mm off centre, version 1 missed 2 of 30.
- It expects a table that is lighter than the board.

## How it works
It compares the picture with a coarse map of how bright the board is, tries positions and turns until the two match
best, and moves the saved pose by the same amount. `match` is how well they agree; right places scored 0.65 or more, wrong ones up to 0.5, and below 0.58 it refuses.

## On the real arm
Not tried. The board's map comes from a photo of the real board, but the camera's position on the wrist is an
estimate. Before the first press, slowly and with a person at STOP:
1. Save `overview` and `above_<button>` on the real arm, the second 40 mm over the button and pointing straight down.
2. With the board in its usual place, run the program with `NEAR` and `PRESS` set to 40, so that it doesn't go down
   (it will say `missed` or `can't tell`).
   Add the reported `moved_x_mm`, `moved_y_mm` and `turned_deg` to `USUAL` in the program. That cancels most of the
   camera's error.
3. Move the board by a known amount and check that the report agrees.
4. Which lights change depends on the software in the chip and the FPGA. The rules in `verdict` are the simulator's
   guess: check them for each button.
