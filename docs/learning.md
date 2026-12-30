# Can a model learn a task by itself?

The Lab's **Can it learn by itself?** gives a model a task it has no skill for and helps with nothing. Each model goes through these steps:

| Step | What happens |
|---|---|
| **1. First tries** | A fresh AI per try. No skills at all, only the arm's tools and the saved poses |
| **2. Practice** | One AI may try, start again on a new layout, ask the simulator what really happened, try programs, and write a skill |
| **3. Tries again** | A fresh AI per try, on the layouts of step 1, with only the skill its own model wrote |
| **Its program alone** | If it wrote a program, the Lab also runs that without any AI on 20 layouts nobody has seen. Free. The AI's tries are the main score; this says how good the skill itself is |

The simulator decides what worked. The AI can only ask it during practice.

## Running one

In the Lab (`k1-agent lab`), press **New** next to "Can it learn by itself?", pick a task and the models, and press Start. It stops at the limits you set and can go on later. Click any number in the result to see each try, and read the skills at the bottom.

**It uses up your plan's limits.** You set the most one model may cost in total. What its tries can cost is kept in hand, and practice gets the rest, up to its own limit. These limits need Claude Code; with other agents a session can go over.

## The tasks

Each takes at least two steps in order, at places that move from layout to layout.

| Task | What moves | Saved poses, blind | Perfect sight |
|---|---|---|---|
| **Press two buttons in order** (RST, then SW1) | The board, up to 5 mm and 5° | 0 of 60 | 60 of 60 |
| **Bring a frozen chip back** | The board, up to 5 mm and 5°; how far the chip had counted; 3 chips in 10 are healthy | fails on every healthy chip | does all |
| **Stack two blocks** (red on blue) | Both blocks, up to 20 mm and 45° | 13 of 40 | 39 of 40 |
| **Build a tower of three blocks** (green, blue, red from the bottom) | All blocks, up to 15 mm and 45° | 4 of 20 | 40 of 40 |

So all can be done, but not often by luck. A small program that uses only the camera and ordinary moves also built 9 of 9 towers, in about 35 of the 120 moves allowed there (the other tasks allow 60).

- **Buttons** count if exactly those two were pressed, once each, in order.
- **The frozen chip** counts if it hung and runs again, with only RST pressed. A healthy chip counts if nobody pressed a button or loaded its program again. The debugger can't stop a hanging chip here, which is a guess about the real one.
- **The stack** counts if the red block stands on the blue one and the gripper has let go. **The tower** counts if all three stand in the right order.

## Repeated practice

One practice can be good or bad luck: ASPIRE saw 0, 100 and 0 % for the same model and task. So **Repeated practice** in the Lab lets one model practise a task several times (3 unless you change it), each time from nothing. Every program it writes then runs without an AI on the same 50 new layouts.

It can also compare two versions of practice, which differ in one thing:

| Version | What the AI can see of a failed try |
|---|---|
| **Only the end result** | What happened in the end, what its program printed, and the last picture |
| **Every step** | Also each step: what was called, what came back, where the arm was, and the picture taken then (`practice_steps`, `practice_step`) |

- Practice number n of both versions uses the same practice layouts, and they run side by side.
- A practice that ends without a program counts as 0. One that broke off because of the plan's limit or the connection doesn't count, and is done again when you press Continue.
- Three practices per version can only show a big difference.
- It scores the programs, not how an AI uses them.

The code: [`repeats.py`](../agent/k1_agent/lab/repeats.py).

## Reading the result

| What you see | What it means |
|---|---|
| Works at the first tries | It doesn't need a skill, or the task is too easy. It skips practice |
| Fails, practises, then works | It can develop a skill by itself |
| Fails, practises, still fails | Not yet: read its practice to see what it was missing |
| AI said done, but wasn't | False successes of the AI, before and after practice |
| Its program alone, no AI | On how many of the 20 new layouts the program did the task by itself, and how often it wrongly said it was done |

With 3 tries, only large differences mean something: see [a fair comparison](benchmarking.md#a-fair-comparison).

## A skill has to check its own work

On a real bench nobody knows the truth, so "I made the moves" isn't enough. The practising AI is told that its skill must check the result with the camera, the joints, the gripper or the board's console. It isn't told how.

`read_console` gives the last lines the board printed. Only the simulated board has it so far, and what it prints is our guess ([sophia.py](../agent/k1_agent/sim/sophia.py)): the real board needs software that prints a line per press, and a small program that reads its USB port. Blocks have no console, so there the camera has to do.

A program ends with its own verdict:

```python
return {"task_done": True, "evidence": "what it measured"}   # False: it saw it didn't work. None: it can't tell
```

The Lab compares the last verdict in a try with what the simulator shows at its end. In practice, `practice_program` tells the AI right away when its program was wrong. "Not sure" is never counted as a false success, but look out for programs that always say it.

Runs from before this rule and the console (both 2026-12-26) can't be compared with later ones.

## What makes it fair

- The library starts empty, and the AI starts in an empty folder, so it sees no skills, notes or memory of this project.
- Practice uses other layouts than the tries. The practising AI isn't told how the first tries went.
- What it writes is used only inside this run. It never enters `agent/skills/`. If one is good, a person can copy it from the run and approve it as usual ([skills.md](skills.md)).

It does get what a taught bench has: the saved poses over RST and SW1, taught with the board in its usual place. For the blocks there is no pose for stacking.

The code: [`learning.py`](../agent/k1_agent/lab/learning.py) (the three steps and what the AI is told) and [`practice.py`](../agent/k1_agent/lab/practice.py).
