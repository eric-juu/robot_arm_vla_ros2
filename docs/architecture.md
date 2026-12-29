# How the autonomous lab bench fits together

**The goal:** a person gives a general instruction. The system carries it out, checks the result, and when it keeps failing it practises, writes a skill and tries again, without a person.

**Today** the whole loop runs by itself for four tasks, in the simulator: pressing RST and then SW1 on the Sophia Lake, stacking the red block on the blue one, building a tower of three blocks, and taking that tower apart into a row. A job can have several steps. For other tasks and the real arm, parts of it are still missing.

## The loop

```mermaid
flowchart TD
    A[1. Instruction from a person] --> S{Does the bench<br/>look all right?}
    S -- no --> P[Ask a person]
    S -- yes --> B[2. A fresh AI does the task<br/>with the skills it has]
    B --> C{3. Did it work?<br/>AI says so AND the witness confirms it}
    C -- yes --> D[Done]
    C -- "no, first time" --> S
    C -- "no, twice in a row" --> H[4. Practise in the simulator<br/>and write a skill]
    H --> I{5. Test without AI on 20 new layouts:<br/>18 work, and never a wrong done}
    I -- fails --> H
    I -- "fails again" --> P
    I -- passes --> J[6. Skill joins the learned skills]
    J --> B
    B -- "accepted skill keeps failing" --> H
    B -- "a second accepted skill fails too" --> P
```

Who does what:

- **The coordinator** decides what happens next. It is ordinary code with fixed rules, not an AI ([`coordinator.py`](../agent/k1_agent/lab/coordinator.py)).
- **The AI** does the task, practises and writes the skill. These can be two different ones: a strong model that practises, and a cheaper one that does the daily work with the skill.
- **The simulator** is the judge in practice and in the skill's test. In the job itself the coordinator never asks it: it uses only what a real bench would know. What really happened is written beside each decision, so you can check the coordinator.

## Jobs with several steps

A job can be a list of steps, such as "build the tower, then take it apart into a row". In the Lab, press **Add a step**.

- **Every step goes through the whole loop above**, with its own tries, its own check and its own practice. Only the step that keeps failing is practised.
- **The next step starts only when the witness has confirmed the one before.** It starts from where the blocks really lie then.
- **A fresh AI does each step.** It gets that step's instruction and is told which steps are done and which come later.
- **The steps share** the skills and the spending limit. A new skill never replaces one that belongs to another task.
- **If a step needs a person**, the job stops there. "I put it right" means: things are back as they were when that step began.

The witness checks each step when it ends, not again later. All steps of a job have to use the same things on the table, so buttons and blocks can't be mixed yet.

## The witness: who confirms the result

An AI sometimes says "done" when it isn't, so each task has a second opinion that doesn't come from the AI:

| | Buttons | Blocks |
|---|---|---|
| **Confirms "done"** | The board's console reports exactly the right buttons, once each and in order | The wrist camera looks at the top block from two places. Its size and position only match in both if it stands at the right height. The colours under it have to be in the right order |
| **Before starting** | The console is alive, and nothing restarts by itself | All blocks are there and within reach |
| **After a failed try** | Starts over, with the board in the same place | Puts down what the gripper still holds, and goes on from where the blocks are |

If the camera can't tell, it looks again from two other sides. If it still can't, and the AI says it is done, that is not counted as a failed try: the job asks a person to look, because practising wouldn't help if the AI is right. If the console shows nothing, the press counts as not done. The code: `Console` and `Camera` in [`coordinator.py`](../agent/k1_agent/lab/coordinator.py), and `StackCheck` in [`blocks.py`](../agent/k1_agent/blocks.py).

**How good is the camera check?** In the simulator, on 143 three-block towers put there without AI, it confirmed all 76 correct ones (7 of them only from another side) and none of the 67 wrong ones, such as towers in the wrong order or a red block on two others side by side. If the red block is buried under another one, it may answer "can't tell". One known gap: a block that balances more than 15 mm off centre can still stand, so the camera may confirm what the Lab's rule calls a miss.

**A row of blocks** counts if all three lie on the table, blue in the middle, neighbours 45 to 120 mm apart and in a straight line (15 mm at most beside it). On 116 layouts put there without AI, right and wrong ones, the camera and the simulator agreed every time.

The arm looks from high enough not to touch what it checks. An early version knocked the tower over.

## Running a job

In the Lab (`k1-agent lab`), press **New** next to **Jobs**, pick a job, the AI that does it and the AI that practises (or "the same AI"), and press Start.

**It uses up your plan's limits**, up to the spending limit of the job. If your plan's limit is reached, the job pauses, and **Continue** goes on where it was.

| It ends as | When |
|---|---|
| **Done** | The AI says so, and the witness confirms it |
| **Needs a person** | Something looks broken or is out of reach; or the AI says it is done and the camera can't tell; or the practice sessions gave no good skill; or two accepted skills in a row kept failing on this bench |
| **Paused** | You pressed Stop, a limit was reached, or the AI couldn't work |

**When an accepted skill keeps failing**, whoever practises gets that skill and what the AIs reported, and writes a better one. If that one passes its test and fails on the bench too, the bench is probably different from the simulator, so a person is asked.

To see how it handles a problem, break something under **More settings**.

**The learned skills** are in `~/.k1_agent/experiments/learned/`. The next job starts with them, so it shouldn't have to learn the same thing twice. Replaced ones are kept in `old/`. **Only jobs in the simulator use them.** For the real arm, a person still has to copy a skill and approve it ([skills.md](skills.md)).

## What works where

| Step | In the simulator | On the real bench |
|---|---|---|
| Do an instruction | Yes, any task | Yes |
| Notice that something is wrong | All four | Not yet: the real console can't be read, and the camera's place on the wrist isn't measured |
| Confirm the result | All four | Not yet, for the same reasons |
| Start practice by itself | All four | Jobs don't run on the real arm yet |
| Practise and write a skill | All four | Never: practice stays in the simulator |
| Accept a skill | By rule, for the simulator | A person |

What the coordinator can't tell: a missed press from a button or chip that is dead. It then practises twice for nothing, and asks a person when the second skill that passed its test still fails on the board.

## The parts

```
person ── instruction ──► AI agent (Claude Code, Codex or an API model)
                            │  reads ◄── skill library (notes and programs)
                            │  uses the arm's tools
                            ▼
                          k1_web (limits, speed cap, STOP) ──► real arm, or the simulator

Lab (simulator only): jobs, comparisons, learning runs, self-running tests ──► results, learned skills
```

- **AI agent:** thinks, looks, moves and judges its own work.
- **Skill library:** what it has learned. A program runs without an AI, so routine steps are fast and free.
- **k1_web:** every move goes through it. No skill can get around it ([safety.md](safety.md)).
- **Lab:** where practice and tests happen, so mistakes cost nothing.

## What is still missing

1. **Practice for any task.** It needs a simulated scene and a way to tell whether the task was done. Both are made by hand for the four tasks above, and an instruction in plain words has neither. This is the hardest part.
2. **Steps that the system works out by itself.** Today a person lists them, from the four tasks above. Steps that mix buttons and blocks need a scene with both.
3. **A witness for every new task.** The console and the camera check only cover these four.
4. **The real bench:** reading the real board's console, measuring where the camera sits on the wrist, and checking a simulator-made skill slowly on the real arm with a person at STOP.

Whatever is automated, these stay: the safety limits, STOP, the spending limits, and practice only in the simulator.

## Does the learning part work?

In one small test (5 tries per model, simulator only, 2026-12-27) the models got a two-button task without any skill:

| Model | Before practice | After practice | Its program alone, no AI |
|---|---|---|---|
| Sonnet 5.6 | 2 of 5 | 5 of 5 | 20 of 20 |
| Opus 5.6 | 4 of 5 | 5 of 5 | 19 of 20 |
| Opus 5.5 | 0 of 5 | 0 of 5 | 0 of 20 |

So practice and the test of a skill can work without help, depending on the model. How that is measured: [learning.md](learning.md).
