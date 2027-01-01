# The benchmark

How well do models work out programs for the arm, what does it cost, and do skills carry over to new tasks? The method follows [ASPIRE](https://arxiv.org/abs/2607.00272): a model works on practice layouts and writes one program per task. That program then runs **without an AI** on new layouts nobody has seen, and the simulator decides whether it worked.

It's in the Lab (`k1-agent lab`): press **New** next to **Benchmarks** and choose what you want to find out. The code: [`benchmark.py`](../agent/k1_agent/lab/benchmark.py).

## What it can find out

| Metric in ASPIRE | Choose | What you get |
|---|---|---|
| Success rates | How well does each model learn? | A score per model and task, from the worst to the best practice |
| Model ablation | The same, with several models | The same table with a line per model. Everything but the model stays the same |
| Success vs cost frontier | Nothing more to run | A dot per model. The dashed line joins those that nothing cheaper beats |
| Efficiency across episodes | Does it get cheaper with experience? | The cost per task, with and without the skills from the tasks before |
| Zero-shot transfer | Do skills help on a new task? | The success of programs written without trying anything, with and without skills from other tasks |

**Test programs that exist already** runs saved programs on new layouts. No AI, no costs.

## What you can change

- **Models:** any harness and model, written `harness:model@effort`. Type one in if it isn't listed. One effort level can be set for all models that don't name their own.
- **What it starts with:** any skills saved here, from the skill library, jobs, or earlier practices. "What the same model wrote" gives practice 1 the program of the earlier practice 1, and so on. Up to 6 different starts can be compared.
- **Keeps what it learns:** a skill joins the library for the tasks after it if its program works on 8 of 10 separate layouts, without a wrong "done". The AI can also go back at the end to the tasks whose skill wasn't good enough.
- **Can look up every step of a failed try:** otherwise it only sees how the try ended, what its program printed and the last picture.
- **Only a program counts:** tells the AI that notes score 0 and that it should use its budget. Benchmarks until December 31, 2026 used older instructions in which a program sounds optional. Compare models with the same setting.
- **How much:** practices, new layouts, cost and time limits, seeds, and how far things move.

Before you press Start, the form says how many practices that is, what it can cost at most, and what to know about the models you chose.

## Reading it

- A practice without a program counts as 0. One that broke off because of the plan's limit or the connection doesn't count, and is done again when you press **Continue**.
- Three practices can only show a big difference. Look at the range, not only the average.
- **Reference** is a fixed program that knows where everything is. It shows that the layouts can be done. It runs in the simulator's fast mode, not with the arm's real timing.
- **Show together with** adds other benchmarks to the table and the charts. Only the same tasks and seed make a fair comparison; the page says when they differ.
- It scores the programs, not how an AI uses them. For that, see [learning.md](learning.md).

## Where the results are

In `~/.k1_agent/experiments` (`experiments_dir` in `config.yaml`), outside the repository. It is the only copy.

| File | What it holds |
|---|---|
| `benchmarks/<id>/about.json` | The settings, the code's version, and the runs that belong to it |
| `benchmarks/<id>/tests.jsonl` | Every run of a program: layout, whether it worked, what it said |
| `runs/<id>/rows.jsonl` | Every practice of one task: cost, time, what it wrote |
| `runs/<id>/trials/` | What the AI did, its pictures, and the programs |

The page saves all of a benchmark as a file, or a table for a spreadsheet with one line per practice. `http://127.0.0.1:8091/api/benchmarks.csv` has the table of all benchmarks while the Lab runs. Results of the older "Repeated practice" still open, but can't be continued.

## Adding a harness or a model

A new model needs nothing but its name. If the harness doesn't report costs (all but Claude Code), add its price to [`pricing.yaml`](../agent/pricing.yaml), or its cost stays unknown.

A new harness needs a runner and a line in [`harnesses.py`](../agent/k1_agent/harnesses.py), which says how.

| Harness | Reports its cost | Stops at the cost limit |
|---|---|---|
| Claude Code | yes | yes |
| Antigravity | worked out from `pricing.yaml` | yes, needs the price |
| Codex | worked out from `pricing.yaml` | no, only at the time limit |
| Anthropic, OpenAI and Gemini APIs | worked out from `pricing.yaml` | no, only after 400 turns |

Codex has never done a benchmark here, for lack of an account.
