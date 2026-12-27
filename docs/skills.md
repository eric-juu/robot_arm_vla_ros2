# Teaching the arm a new skill

For anyone who wants to teach the arm a new movement or task. You don't need a real arm: everything up to the last step happens in the simulator.

How a skill is measured is in [benchmarking.md](benchmarking.md).

## What a skill is

A skill is **a short, tested lesson that an AI reads before it does a task**, such as "how to press a small button when the board may have moved". There are two kinds:

| Kind | Files | Use it when |
|---|---|---|
| **Note** | `<name>.md` | The AI has to look and adjust, because things move |
| **Code skill** | `<name>.md` and `<name>.py` | The same moves work every time. The program repeats them without AI, so it's free to run |

Good skills are about one thing: finding something, moving, gripping, recovering from a problem, or checking a result. A lesson like that helps with new tasks too. A recording of one whole task breaks as soon as something moves.

A skill can't give the arm abilities it lacks (it has no force sensor), and it never replaces the [safety limits](safety.md).

**A few words used below**

- **Joint**: one of the arm's six motors. Angles are in radians (0.1 rad is about 6°).
- **Pose**: a saved name for six joint angles, like `overview`.
- **Layout**: one starting arrangement of the scene, for example the board 3 mm to the left and turned 2°.
- **Seed**: the number that decides which layouts you get. The same seed gives the same layouts.

## What a skill looks like

Skills live in [`agent/skills/`](../agent/skills), and drafts wait in `agent/skills/pending/`. Names use lowercase letters, digits, `-` and `_`, up to 48 characters.

### The note

```markdown
---
name: press-rst
description: Press the Sophia Lake's RST button with the stylus, when the board is in its usual place
type: routine
needs: [stylus, "saved poses above_rst, near_rst, press_rst"]
version: 1
status: draft
tested:
  simulator: 5 of 5 presses, board in its usual place
  real arm: not yet
---

## Problem
RST is small, so a small sideways error misses it. Coming straight down from a saved pose avoids that.

## Use when
The board has not moved since the poses were saved.

## Don't use when
The board was moved or turned: the poses are blind and will miss.

## Steps
1. Go to `above_rst`, then `near_rst`, one at a time.
2. Go to `press_rst`.
3. Go back to `near_rst`, then `above_rst`.

## Check it worked
Look at a fresh frame. The program only knows that the arm got there, not that the button went down.

## Stop if
A move returns `not_reached` before `press_rst`: something is in the way. Go back to `above_rst` and ask.

## Known problems
In the simulator the stylus brushes the connector next to the button on its way up.
```

| Field | What to write |
|---|---|
| `name` | The same as the file name |
| `description` | **The most important line.** Until the AI opens a skill, this is all it sees, so say *when* to use it |
| `type` | `find`, `move`, `grip`, `recover`, `check` or `routine` |
| `needs` | Tools, poses or objects that must be there |
| `version` | Add 1 whenever the steps change, and test again |
| `status` | `draft`, `sim-tested`, `approved` or `arm-tested` |
| `tested` | What was measured, where, and how often. "5 of 5", not "works well" |

Only `name`, `description` and a body are required by the software. **Nothing checks the other fields yet**, so whoever approves a skill has to.

Tips:

- Write what you *measured*. Mark a guess as a guess.
- Say what failure looks like, not only what success looks like.
- Say which pose any joint angles were measured from.
- Never write instructions that go around the safety rules. An AI follows `AGENTS.md` over any skill.

### The program (code skills only)

```python
def run(k1):
    for name in ("above_rst", "near_rst", "press_rst", "near_rst", "above_rst"):
        result = k1.go_pose(name)
        # pressing pushes against the button, so stopping a little short there is expected
        if not result["ok"] and name != "press_rst":
            k1.note("press-rst: " + name + " failed: " + str(result.get("error")))
            return {"ok": False, "reason": name}
        k1.wait(0.5)
    return {"ok": True}
```

- Look at the result of every move. Each call returns a dictionary with `ok`; a failure also has `error` and `message`.
- Return `{"ok": False, "reason": ...}` when something went wrong.
- Finish somewhere safe, also after a failure. If the gripper holds something, don't open it.

| To | Call |
|---|---|
| Move | `go_pose(name)`, `go_home()`, `move_joints(angles)`, `move_joint_delta(joint, change)`, `set_gripper(0 to 1)`, `stop()`, `wait(seconds)` |
| Look | `observe()`, `list_poses()`, `find_color(color)`, `gray_region(left, top, right, bottom)`, `color_region(left, top, right, bottom)`, `read_console(lines)` (only with a dev board whose console can be read: for now, the simulated one) |
| Tell the operator | `note(text)` |

A program can only `import math`, can't use names that start with `_`, and has a time limit. It moves the arm through the same limits as everything else. `--profile operate` takes away `move_joints` and `move_joint_delta`.

## The development loop

```
 1 practise → 2 diagnose → 3 fix ─┐
      ▲___________________________│   until it works, or the spending limit
                                  ▼
 4 write it down → 5 retest → 6 benchmark → 7 approve → 8 real arm
                                                            │
 9 when the skill, the tools or the model change: back to 5 ┘
```

**When is a new skill worth it?** When the same failure keeps coming back, and it isn't a bug, a broken board or a bad setup. The Lab's **What keeps failing** lists those: see [self-running-tests.md](self-running-tests.md#what-keeps-failing).

**Keep three sets of layouts apart.** Otherwise you only find out that the skill remembers its homework. The convention here:

| Layouts | Seeds | Used for |
|---|---|---|
| Practice | 1 to 99 | Steps 1 to 3, as often as you like |
| Retest | 101 to 199 | Step 5 |
| Test | 201 and up | Step 6, only for the final score. After you change the skill because of a test result, take a new seed |

The software doesn't enforce this; it's up to you.

Commands are for Git Bash, in the `agent` folder, with the virtual environment active ([how to install](../agent/README.md#install)).

**1. Practise.** By hand: `k1-agent sim sophia`, open the printed link, sign in with `sim`, and move the arm. With an AI: make an experiment in the Lab (`k1-agent lab`) with a practice seed.

**2. Diagnose.** In the Lab, click a failed trial to see every move and every picture the AI had. Ask what went wrong *first*, not what went wrong last.

**3. Fix it** and try again. Change one thing at a time.

**4. Write it down** as `skills/pending/<name>.md`, starting from the example above. An AI can also draft one: it does that with its `save_skill_draft` tool, and `k1-agent run` offers it after a success. A draft made during a Lab trial stays with that run, in `~/.k1_agent/experiments/runs/<run>/skills/pending/`; copy it if you want to keep it.

**5. Retest.** Somebody who didn't write the skill should be able to use it. Let a fresh AI try it on retest layouts, with only the skill to go by: see [with and without a skill](benchmarking.md#with-and-without-a-skill).

A code skill can be replayed without AI. In one terminal run `k1-agent sim sophia`, in another:

```bash
export K1_WEB_TOKEN=sim
k1-agent --url http://127.0.0.1:8090 skills run press-rst --repeat 10 --reset-pose overview --allow-motion
```

This needs an *approved* skill, so approve it in a copy of the folder, or approve it and take it out again if it fails. **PASS only means the program didn't report a problem.** Check the result yourself: the simulator's page lists which buttons were really pressed. This also repeats one layout only.

**6. Benchmark** on test layouts, with and without the skill: [benchmarking.md](benchmarking.md).

**7. Approve.** A person does this, never the AI:

```bash
k1-agent skills pending             # what is waiting
k1-agent skills show press-rst      # read all of it, the program too
k1-agent skills approve press-rst   # or: reject press-rst (deletes the draft)
```

Approving **replaces** a skill that has the same name, without asking. Look at `k1-agent skills list` first. (`skills show` prints the approved one if both exist, so read the draft in `skills/pending/`.)

**8. Confirm on the real arm**, slowly, with a person at STOP. The *method* carries over from the simulator; the *numbers* need checking again:

- Poses are stored separately, so save them again on the real arm.
- Objects are in other places.
- Grip, friction and how far the arm sags are partly guesses in the simulator. `pen-to-box` had to be corrected for that.

Then fill in `real arm:` under `tested`, with the date.

**9. Test again** when the skill, the arm's tools or the model changes. A result belongs to the version it was measured with.

## Before you approve: a checklist

- [ ] The description says when to use it
- [ ] It says when *not* to use it, and when to stop
- [ ] The numbers were measured, and it says from which pose
- [ ] It was retested on layouts it wasn't made with
- [ ] It does better than having no skill, or costs less
- [ ] The program checks every move and ends somewhere safe
- [ ] No other skill has this name

## Examples to copy

| Skill | Shows |
|---|---|
| [`visual-servoing`](../agent/skills/visual-servoing.md) | A note about one general method |
| [`pen-to-box`](../agent/skills/pen-to-box.md) | A code skill from the real arm, with checks, and a record of a failure and its fix |
| [`press-reset`](../agent/evals/sim-skills/press-reset.md) | The smallest code skill |

They are older than the format above, so they don't have all its fields.

## Where this comes from

The structure follows NVIDIA's [ASPIRE](https://research.nvidia.com/labs/gear/aspire/) ([paper](https://arxiv.org/abs/2607.00272)). It stores a skill as the sign of a failure, when to apply the fix, the fix, and where it came from; it keeps practice and test layouts apart; and a second AI must repeat a success before a skill is accepted.

Ours, because a real arm can break things: "stop if", a person's approval, confirming on the real arm, and testing again after changes. ASPIRE tests a skill once, and its authors name that as a weakness.

**Not built yet:** a check of the note's fields, an automatic retest before approval, and a "move to this position" command (skills can only use joint angles and saved poses).
