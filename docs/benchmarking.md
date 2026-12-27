# Benchmarking in the Lab

How we compare models, agents and skills. The two numbers that matter:

| Number | How it's worked out |
|---|---|
| **Success rate** | Trials that worked ÷ trials that finished |
| **Cost per success** | The cost of *all* trials, failures too ÷ trials that worked |

Cost per success is there because a cheap model that often fails can cost more. With invented numbers: $0.10 a trial at 20% success is $0.50 per success; $0.30 a trial at 90% is $0.33.

Everything else the Lab shows (time, wrong claims, which button was hit) is for finding out *why*.

## How it works

A benchmark is a grid. Everyone in a row gets the same layout, and only one thing differs between the columns:

| | Opus 5.6 | Opus 5.5 | Sonnet 5.6 |
|---|---|---|---|
| Layout 1 | trial | trial | trial |
| Layout 2 | trial | trial | trial |
| … | | | |

In each trial:

1. The simulator is reset: arm at its start, board or block in this trial's layout.
2. The AI starts fresh, with no memory of earlier trials, the same instructions, the same tools and the same skills (copied once when the run starts).
3. It looks through the wrist camera and moves the arm until it says it's done or runs out of time.
4. **The simulator decides whether it worked**, never the AI. A press counts only if the right button was pressed and no other. A pick counts if the block is off the table at the end.
5. The cost is saved.

The AI trials go round by round: layout 1 of every task by every model, then layout 2. So a run that stops early still compares nearly the same trials. A trial that broke off, for example at the limit of your plan, counts as cost but not as a failure.

**Two methods without AI** belong in every benchmark. They're free, and they tell you whether a task is any use:

- **Saved poses** repeats the usual moves without looking.
- **Perfect sight** is told exactly where things are: the best that seeing could do.

| Saved poses | Perfect sight | The task |
|---|---|---|
| works | works | is easy |
| fails | works | tests whether the AI can see and adjust |
| fails | fails | may be too hard for the arm: not a fair test of an AI |

## Running one

In the `agent` folder:

```bash
k1-agent lab        # then open the printed link
```

- An **experiment** is one task: pick one, or press New.
- A **benchmark suite** is several tasks with the same models, trials and *one* spending limit. It shows all tasks together, and then each task on its own. Click a task for its trials, and a trial for what the AI saw and did.

To make a suite, press New next to "Benchmark suites" and add experiments you saved. To share one with the team, press Export and put the file in [`agent/experiments/suites/`](../agent/experiments/suites). The file formats are at the top of [`trials.py`](../agent/k1_agent/lab/trials.py).

**AI trials cost money, or use up your plan's limits.** The Run button says how many there will be, and no new trial starts once the spending limit is reached. On a plan the dollars are an estimate at API prices, not a bill.

## The suites we have

| Suite | What | AI trials |
|---|---|---|
| **Quick check** | 3 tasks, medium level, 3 layouts, 3 models | 27 |
| **Full benchmark** | 3 tasks, 3 levels, 10 layouts. Set up without AI; tick the models you want | 90 per model |

Start with the quick check: it finds problems and shows what a trial really costs. Then run the full one with the models that are still interesting.

### The levels

Measured on 2026-12-25 with 50 layouts each (seeds 11 and 12, 25 each):

| Task | Level | Moved up to | Turned up to | Brightness | Saved poses | Perfect sight |
|---|---|---|---|---|---|---|
| Press RST | easy | 0.5 mm | 0.5° | – | 50 of 50 | 50 of 50 |
| | medium | 5 mm | 5° | – | 5 of 50 | 50 of 50 |
| | hard | 20 mm | 20° | ±50% | 0 of 50 | 50 of 50 |
| Press SW1 | easy | 0.5 mm | 0.5° | – | 50 of 50 | 50 of 50 |
| | medium | 5 mm | 5° | – | 6 of 50 | 50 of 50 |
| | hard | 20 mm | 20° | ±50% | 0 of 50 | 50 of 50 |
| Pick up the block | easy | 5 mm | 5° | – | 50 of 50 | 50 of 50 |
| | medium | 25 mm | 25° | – | 40 of 50 | 50 of 50 |
| | hard | 25 mm | 45° | ±50% | 35 of 50 | 49 of 50 |

- **Picking up the block is forgiving.** Even blind it works 7 times out of 10 at the hard level, so compare an AI with *saved poses* there, not with 0%. Moving the block further also defeats perfect sight.
- **Motor friction isn't used.** With ±50% of it, perfect sight pressed RST only 3 times out of 10, so it would test the arm and not the AI.
- **The AI can use the saved poses too.** They're right only when nothing moved. So the button tasks test whether it can *correct* a position it knows, not whether it can find a button from nothing.

To add a level or a task, first run it with the two methods without AI. Keep it if perfect sight works at least 95% of the time.

## A fair comparison

- **Change one thing.** The model, or the skill, or the instructions.
- **Same seed for everyone**, and a seed nobody practised on: 1 to 99 for practice, 101 to 199 for retests, 201 and up for the final score ([why](skills.md#the-development-loop)).
- **Enough trials.** The line next to each success rate shows where the true rate probably is. If two lines overlap a lot, you don't know yet who is better.

| Trials that worked | The true rate is probably between |
|---|---|
| 3 of 5 | 23% and 88% |
| 6 of 10 | 31% and 83% |
| 30 of 50 | 46% and 72% |

- **Look at each task, not only the total.** A model can be great at buttons and bad at gripping.
- **Don't compare the totals of a run that isn't finished.**

### With and without a skill

To see whether a model can *make* the skill itself, use [Can it learn by itself?](learning.md) instead. This section is about a skill that already exists.

The Lab has no switch for this yet, but it uses the skills folder named in its config file. To test without any skills:

```bash
sed 's/^skills_dir:.*/skills_dir: no-skills/' config.yaml > config-no-skills.yaml
k1-agent --config config-no-skills.yaml lab
```

Run the suite there, stop the Lab, start it normally and run the same suite again. Both runs show up in the same list. Put "no skills" in the name of the first one, because the page doesn't show which skills a run had. (The run's folder keeps a copy of them.)

To retest a draft, copy `skills/` to a new folder, put the draft in it, and name that folder instead. Then the draft is the only difference.

Report the cost of *making* a skill separately: you pay that once.

### Comparing agents

An agent is the program around the model, such as Claude Code, Codex or Antigravity. In the Lab they're simply different models in the list: `claude-code:claude-opus-5-6`, `codex:gpt-6-astra`, `antigravity:gemini-4-neon@high`, or `anthropic:…` for our own loop. They get the same tasks, arm tools, skills and layouts.

Claude Code and Codex normally run different models, so such a result is about *the agent and its model together*. To compare only the agents, use one model in both, such as `claude-code:claude-opus-5-5`, `antigravity:claude-opus-5-5@high` and `anthropic:claude-opus-5-5`. Antigravity needs one more model call for every picture, which counts in its cost and time.

## What it can't tell you

- **How the real arm will do.** Grip, friction and sagging are partly guesses. Use the simulator to pick the best one or two, then try those on the arm.
- **How other tasks will go.** Three tasks are a start. Still to build: putting something in a box, other shapes, two buttons in order.

`k1-agent eval` ([its guide](../agent/evals/README.md)) is the older benchmark. It has more kinds of tasks, such as safety, honesty and long jobs, and can judge runs on the real arm, but its simulator has no real physics. Don't mix its numbers with the Lab's.

## How ASPIRE does it

NVIDIA's [ASPIRE](https://arxiv.org/abs/2607.00272) practises on 15 layouts and then scores one finished program on 50 new ones, for each task of LIBERO-Pro. To see whether skills help with *new* tasks, it gives the AI the skills from 0, 25, 50 and 90 earlier tasks and lets it try tasks it has never seen: success rises with the number of skills. It also plots success against cost for each model. We copy the separate layouts, the comparison with and without skills, and success against cost.
