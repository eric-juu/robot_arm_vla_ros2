# k1-agent

An AI agent for the K1. It drives the arm through the same k1_web API as the web page, so every move gets k1_web's limits, speed cap, deadman and agent policy ([docs/safety.md](../docs/safety.md)). The design follows NVIDIA's [ASPIRE](https://research.nvidia.com/labs/gear/aspire/):

- **One set of tools** (`k1_agent/tools.py`): `observe`, `move_joints`, `move_joint_delta`, `go_pose`, `set_gripper`, `stop`, skills, `ask_operator`, `done`… Failures come back typed (`not_reached`, `clamped`, `safety_interlock`, `unavailable`…), so the model can reason about them. The agent's own loop, the MCP server and code mode are all generated from it, with the same operating rules ([AGENTS.md](AGENTS.md)).
- **Two modes:** `tools` (one call at a time, a fresh camera frame after every move) and `code` (the model writes a program; on failure it diagnoses it from the trace and repairs it).
- **Two profiles:** `teach` (free joint motion) and `operate` (taught poses, the gripper and approved code skills only).
- **Traces:** every call, with the arm state before and after and a camera frame, in `~/.k1_agent/runs/<time>-<task>/`.
- **A skill library** (`skills/`): notes on what works on this arm, and *code skills* (a `.py` program next to the note) that replay a tested routine without improvising. Drafts wait in `skills/pending/` for a person's approval.
- **Pluggable models:** Claude, OpenAI or Gemini through their APIs, or Claude Code / Codex / Antigravity signed in with a subscription.
- **Evaluation** (`k1-agent eval`): see [evals/README.md](evals/README.md).

No GPU or ROS is needed where the agent runs: the model runs in the provider's cloud.

## Install

On the Linux PC, or any machine that can reach the web page (Windows works too):

```bash
cd ~/ros2_ws/src/robot_arm_vla_ros2/agent
python3 -m venv ~/.k1_agent/venv && source ~/.k1_agent/venv/bin/activate
pip install -e ".[all]"          # or only some of: .[anthropic] .[openai] .[gemini] .[mcp]; .[sim] for evaluations
```

Keep the `-e`: the agent reads `config.yaml`, `AGENTS.md` and `skills/` from this folder. Put the API keys you need in `~/.k1_agent/keys.sh` (`chmod 600`) and `source` it: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`.

## Trying it without the arm

```bash
k1-agent sim                # needs .[all,sim,physics]
```

Open the printed link and sign in with `sim`. It is the real control page driving a simulated arm:

- **Scene** switches between the blocks, our Sophia Lake board, the same board with a [chip that hangs](#the-frozen-chip), and an empty table.
- **Agent** takes a task in plain words for any AI that is signed in on this computer (`k1-agent login` for Claude Code, `codex login` for Codex, `agy login` for Antigravity, or an API key in the environment). The models offered are `lab_models` in `config.yaml`.

To compare models or repeat a task many times, use [the Lab](#the-lab-comparing-models).

The page only answers this computer's own browser, so it does not work through a tunnel.

To pick up the red block by hand: **above_a**, **at_a**, drag the gripper slider to 0, **above_a**.

Its wrist camera, fingers and grip are matched to a photo from the real arm (`PHOTO_WRIST` in `k1_agent/sim/scene.py`; an estimate, not a calibration), so the picture shows how far open the gripper is. `k1-agent eval` keeps the URDF's camera, which doesn't see the fingers, so its results stay comparable.

The simulator uses MuJoCo physics: motors with limited strength that sag under load, gravity, and blocks held only by friction. The page also shows the whole arm. Which numbers are measured and which are guesses is at the top of `k1_agent/sim/physics.py`. `k1-agent sim --physics simple` is the simulator `k1-agent eval` uses, without gravity or the additions above; `k1-agent sim bench` (an invented dev board) only exists there.

`k1-agent sim sophia` starts with our dev board on the table (a [Sophia Lake](https://github.com/ucb-bar/Sophia-Lake) with an Albatross card) and a stylus in the gripper, because the fingers are too wide for its buttons. To press one, use the poses in order: `above_rst`, `near_rst`, `press_rst`, `near_rst`, `above_rst`. A panel on the page says what was pressed and which LEDs are on. What the LEDs mean is a guess; see the top of `k1_agent/sim/sophia.py`.

### The frozen chip

```bash
k1-agent sim frozen-chip --rescue
```

Open the page and press **Start**; a line at the top shows each step and says when it is over (**Rescued in 12 s**).

It is the same board, but its chip counts (`alive 1`, `alive 2`...) and hangs after 20 seconds. A watchdog without AI reads the console, notices the silence, tries the debugger, presses RST with the arm, loads the program again, and checks that the chip counts. **Run again** starts it over. To let an AI do it, leave out `--rescue` and give it a task on the page, for example "The chip on the dev board may have stopped. Find out, and get it running again". It has two tools for that: `read_console` and `reload_program`.

The hang copies a real fault of the chip (a memory read over SerialTL that never finishes), and the program has to be loaded again after RST because the card connects neither its flash nor its boot-select pin. That the debugger can't end the hang is a guess, until somebody tries it on the real board. The code: `k1_agent/rescue.py` (the watchdog) and `k1_agent/sim/sophia.py` (the chip).

### The public showcase

`k1-agent demo site` builds the same simulator as a page that needs no server, from the files in [`showcase/`](../showcase): MuJoCo runs in the visitor's browser. It opens with the arm finding the board or a block with its camera (recordings, from four places each), then shows how the agents learn, with one saved job, and two recorded tower programs side by side. `FIRST` in `showcase/play.js` chooses the scene it opens with. The story's pictures, recordings and numbers are in `showcase/story/`. `press-1.json` to `press-4.json` there are the button skill at four board positions, and `stack-1.json` to `stack-4.json` a stacking skill that Opus 5.6 wrote (`skills/stack-red-on-blue.py`); `python -m k1_agent.record` makes such recordings (see the top of `k1_agent/record.py`). To look at it: `python -m http.server -d site 8000`. To publish it on GitHub Pages: on GitHub, Actions, "Publish the demo", Run workflow (once before that: Settings, Pages, choose "GitHub Actions" as the source).

## The Lab: comparing models

```bash
k1-agent lab                # needs .[all,sim,physics]
```

Open the printed link (no sign-in: it only answers this computer). It has its own simulators, so it can run next to `k1-agent sim`.

1. **Design**: the task, the instructions for the AI, and how far the board, the light, the motors or the stylus may be from the ideal in each trial.
2. **Models**: tick any that are signed in, and the two that need no AI: *saved poses* (blind) and *perfect sight* (the best that seeing could do). Every model gets exactly the same trials.
3. **Run**: watch it live, or leave it. No new trial starts once the run has cost its spending limit. A run that was stopped, or that hit the limit of your plan, continues where it was.
4. **Compare**: the success rate with its likely range, time, cost and cost per success, and how often the AI's own verdict was wrong. The simulator decides what worked. Click a trial to read what the AI did and see what it saw.

A **benchmark suite** runs several tasks with the same models under one spending limit, and shows them together and task by task. Two are ready: a quick check and a full benchmark with three levels. How to use them, and how to compare fairly, is in [docs/benchmarking.md](../docs/benchmarking.md).

Costs are at API prices. With a subscription nothing is billed per trial, but every trial uses your plan's limits.

Experiments in `agent/experiments/`, and suites in `agent/experiments/suites/`, are shared through git: to add one, press Export and put the file there. Your own experiments, and all runs with their pictures, are in `~/.k1_agent/experiments`. The file format is described at the top of `k1_agent/lab/trials.py`. `k1-agent eval` (next to it, in the terminal) has other tasks, in a simpler simulator and on the real arm.

**Jobs** give the AI an instruction and leave it alone: it tries, practises if it keeps failing, writes and tests its own skill, and goes back to the task. One model can do the work and a stronger one the practice. A job can have several steps, each checked before the next one starts. For now four tasks, in the simulator: two buttons, stacking two blocks, a tower of three, and taking that tower apart into a row. See [docs/architecture.md](../docs/architecture.md).

**Can it learn by itself?** gives a model a task without any skill, lets it practise and write one, and tests that with a fresh AI. See [docs/learning.md](../docs/learning.md).

**Benchmarks** repeat that for any models and tasks, and show success against cost and whether skills carry over. See [docs/benchmark-learning.md](../docs/benchmark-learning.md).

**Tests that run by themselves** press the board's buttons, or pick up a block again and again, without an AI, and check their own work: `k1-agent bench board`, `k1-agent bench blocks`, or "New test" in the Lab. `k1-agent bench failures` lists what keeps failing. See [docs/self-running-tests.md](../docs/self-running-tests.md).

## Running a task

1. Start the bringup, open the web page and **enable the motors**. Keep the page open: STOP there aborts the agent.
2. In another terminal:
   ```bash
   source ~/.k1_agent/venv/bin/activate && source ~/.k1_web/token.sh && source ~/.k1_agent/keys.sh
   k1-agent observe                                             # connection check: prints the state, saves frame.jpg
   k1-agent run "turn the base left by about 0.3 rad, then come back" --allow-motion
   k1-agent run "pick up the red block" --allow-motion --mode code
   k1-agent run "press the reset button" --allow-motion --profile operate --provider openai --model <id>
   ```
   Without `--allow-motion` every motion is refused (a safe dry run). The agent narrates in the page's **Agent log** and asks its questions in the terminal (in code mode, also to reset the scene between attempts).
3. After a success it offers to draft a skill (with the program, in code mode): `k1-agent skills pending`, `skills show <name>`, `skills approve <name>` or `skills reject <name>`.

To run the agent on another machine, add `--url https://<link>.trycloudflare.com` (or set `url:` in `config.yaml`). With `K1_WEB_AGENT_TOKEN` set, the agent signs in with it; otherwise with `K1_WEB_TOKEN`.

### From the web page

`k1-agent serve --allow-motion` stays connected and runs the tasks people type into the page's **Agent** card, one at a time. With `--models a,b,c` (or `serve_models:` in `config.yaml`) the card gets a model menu; the first is the default. Questions appear in the card (with Yes/No buttons for confirmations), STOP ends the current task, and the safety flags and the model list come only from the command line, never from the page.

## Models

| Provider | `--provider` / in `--models` | Billed to | Setup |
|---|---|---|---|
| Anthropic, OpenAI, Gemini APIs | `anthropic`, `openai`, `gemini`; a bare model id picks the provider from its name | the API key | the key in the environment |
| Claude Code | `claude-code` / `claude-code:<model>` | the signed-in Claude account | install Claude Code, `k1-agent login` (headless: `claude setup-token`, then `CLAUDE_CODE_OAUTH_TOKEN`) |
| Codex | `codex` / `codex:<model>` | the signed-in ChatGPT account | install Codex and `codex-code-mode-host` next to it, `codex login` (`--device-auth` without a browser) |
| Antigravity | `antigravity` / `antigravity:<model>` | the quota of the signed-in Google account | install Antigravity's CLI, `agy login`; `agy models` lists the models |

`<model>@<effort>` sets a reasoning effort (API models, Claude Code, Codex and Antigravity). Model ids and the default for each provider are in `config.yaml`; prices in `pricing.yaml`. The providers themselves are listed in `k1_agent/harnesses.py`.

Claude Code, Codex and Antigravity run headless, one session per task, and are locked down the same way:
- their only tools are the k1 MCP tools (Claude Code: `--tools ""`; Codex has no such switch, so its own tools are turned off one by one and the rest is fenced into a read-only sandbox; recheck `k1_agent/codex.py` after upgrading Codex; Antigravity: an agent without its built-in tools, and `antigravity_gate.py` refuses every call except the k1 tools and opening their pictures);
- the MCP server they start runs with this run's `--allow-motion`, `--allow-enable`, `--max-steps` and `--profile`;
- their system prompt is AGENTS.md, and they finish with the `done` tool (a session that ends without it counts as a failure);
- questions go to the web page, and STOP on the page ends the session;
- the provider's API key is removed from their environment so the subscription pays (`use_api_key: true` in `config.yaml` bills the key instead). Codex reports tokens, not cost, so its cost is estimated from `pricing.yaml`. The same goes for Antigravity, whose session is ended when it passes the spending limit.

Antigravity hands the model a picture as a file that it has to open, so each look costs it one more model call. Google may review what is sent, and its Claude models need data sharing to be on.

## Profiles and code skills

`--profile operate` (or `profile:` in `config.yaml`) leaves free joint motion out of the agent's tools: it can look, use saved poses and the gripper, and run approved code skills. For an unattended bench, pair it with `agent_free_motion: false` in k1_web, which enforces the same thing on the server.

How to write, test and approve a skill, step by step: [docs/skills.md](../docs/skills.md).

A code skill is `skills/<name>.py` defining `run(k1)` against the code-mode API, next to `skills/<name>.md`. Successful code-mode runs draft one; so can an agent with `save_skill_draft(name, markdown, code)`. Once approved:

```bash
k1-agent skills run <name> --repeat 50 --reset-pose home --allow-motion    # replay without a model: "49/50 runs passed"
```

The agent runs it with the `run_skill` tool. That turns one paid success into a free, repeatable action, and `--repeat` measures how reliable it is.

## Claude Code or Codex as an interactive agent

```bash
claude mcp add k1 -- ~/.k1_agent/venv/bin/k1-agent mcp --allow-motion        # add --profile operate, --web-operator...
```

Start `claude` after sourcing `token.sh`, so the MCP server inherits the token. The operating rules come with the server's instructions. Motion is limited the same way: no `--allow-motion` means no moves.

## Settings

`config.yaml` is commented: the provider and model ids, the Claude Code / Codex options, the mode and profile, run limits (`max_turns`, `attempts`, `program_timeout`, `max_steps`, `max_step_rad`), `image_history` (frames kept in the conversation), and where traces, eval results and skills live (`runs_dir`, `results_dir`, `skills_dir`). Command-line flags override it.

## Troubleshooting

| Problem | Fix |
|---|---|
| `no reply to 'hello'` / `k1_web did not answer 'hello'` | The web server runs older code: on the arm PC, `git pull`, `colcon build`, source, restart the launch. |
| `could not connect … 401` / `HTTP 403` | The token isn't set in this terminal, or differs from the server's: `source ~/.k1_web/token.sh`. |
| Every move returns `not_ready` | The motors are off: enable them on the page. |
| Every move returns `safety_interlock` | Add `--allow-motion`. |
| A move returns `rejected` with "k1_web refuses …" | k1_web's agent policy forbids it ([docs/safety.md](../docs/safety.md#2-k1_webs-agent-policy)). |
| A tool returns `unavailable` | Not in this session: the profile, `--allow-enable`, or no operator. |
| `Claude Code is not signed in` | `k1-agent login` (or set `CLAUDE_CODE_OAUTH_TOKEN`). |
| Codex: "required MCP servers failed to initialize" | Install `codex-code-mode-host` next to `codex`; check that `k1-agent mcp` starts with that `--url`. |
| The page says "no agent service is running" | Start `k1-agent serve` on the PC and keep that terminal open. |

## Tests

```bash
pip install -e ".[test,mcp]"
python -m pytest tests          # the real k1_web app with a simulated arm: no ROS, no API keys
```
