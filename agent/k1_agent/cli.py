"""
k1-agent command line.

    k1-agent observe [--out frame.jpg]                 check the connection, print the state, save a frame
    k1-agent run "TASK" --allow-motion [--mode code]   run the agent on a task
    k1-agent skills [list|pending|show NAME|approve NAME|reject NAME|run NAME]
    k1-agent mcp --allow-motion                        MCP server for Claude Code / Codex
    k1-agent login [--status]                          sign in to Claude Code (for --provider claude-code)
    k1-agent serve --allow-motion                      take tasks from the web page's prompt box
    k1-agent sim [SCENE]                               a simulated arm to drive in the browser (no arm, no ROS)
    k1-agent lab                                       experiments: compare models on the same trials, in the browser
    k1-agent demo [OUT]                                build the public demo page (GitHub Pages; no server, no AI)
    k1-agent eval run|preview|probes|incidents|perception|label|report|correlate ...
                                                       evaluate models (see evals/README.md)

The k1_web token comes from K1_WEB_TOKEN (or K1_WEB_ADMIN_PASSWORD); API keys from ANTHROPIC_API_KEY,
OPENAI_API_KEY or GEMINI_API_KEY. The claude-code, codex and antigravity providers need no key: they use the
account Claude Code (`k1-agent login`), Codex (`codex login`) or Antigravity (`agy login`) is signed in with.
"""
import argparse
import json
import os
import sys
import threading
import time

import yaml

from k1_agent.claude_code import ClaudeCodeError
from k1_agent.codex import CodexError
from k1_agent.client import K1Client, K1Error
from k1_agent.evals.evaluate import EvalError
from k1_agent.primitives import Primitives
from k1_agent.skills import SkillLibrary
from k1_agent.tools import PROFILES, ArmToolbox
from k1_agent.trace import Trace

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG = os.path.join(AGENT_DIR, "config.yaml")
DEFAULTS = {"runs_dir": "~/.k1_agent/runs", "results_dir": "~/.k1_agent/eval-results",
            "experiments_dir": "~/.k1_agent/experiments", "skills_dir": "skills",
            "profile": "teach"}


def load_config(path: str | None) -> dict:
    path = path or DEFAULT_CONFIG
    with open(path, encoding="utf-8") as f:
        config = {**DEFAULTS, **(yaml.safe_load(f) or {})}
    config["config_path"] = os.path.abspath(path)
    base = os.path.dirname(config["config_path"])
    for key in ("runs_dir", "skills_dir", "results_dir", "experiments_dir"):     # relative to the config file
        config[key] = os.path.normpath(os.path.join(base, os.path.expanduser(config[key])))
    return config


def add_safety_args(p: argparse.ArgumentParser):
    p.add_argument("--allow-motion", action="store_true", help="let the agent move the arm (off by default)")
    p.add_argument("--allow-enable", action="store_true", help="let the agent enable/disable the motors")
    p.add_argument("--max-steps", type=int, help="motion calls allowed in this run")
    p.add_argument("--profile", choices=PROFILES,
                   help="teach: free joint motion; operate: taught poses, gripper and code skills only")


def add_provider_args(p: argparse.ArgumentParser):
    p.add_argument("--provider", choices=["anthropic", "openai", "gemini", "claude-code", "codex", "antigravity"])
    p.add_argument("--model")


def make_prims(config, args, client, trace=None) -> Primitives:
    return Primitives(client, trace, allow_motion=args.allow_motion, allow_enable=args.allow_enable,
                      max_steps=args.max_steps or config["max_steps"], max_step_rad=config["max_step_rad"],
                      tolerance=config["tolerance"], move_timeout=config["move_timeout"])


def make_toolbox(config, args, client, trace=None, operator=None) -> ArmToolbox:
    practice = None
    if config.get("practice"):                  # only the Lab writes this, for a learning session
        from k1_agent.lab.practice import Practice
        practice = Practice(**config["practice"])
    return ArmToolbox(make_prims(config, args, client, trace), SkillLibrary(config["skills_dir"]), operator,
                      profile=args.profile or config["profile"], program_timeout=config["program_timeout"], practice=practice)


def default_physics(scene: str) -> str:
    """Real physics when MuJoCo is installed, except for the one scene only the simple simulator has."""
    from importlib.util import find_spec

    return "simple" if scene == "bench" or (scene not in ("sophia", "frozen-chip") and find_spec("mujoco") is None) else "mujoco"


def cmd_sim(config, args):
    try:
        from k1_agent.sim.scene import PHOTO_WRIST, SCENES
        from k1_agent.sim.server import PHOTO_POSES, SimServer
        kind, poses = SimServer, PHOTO_POSES
        physics = args.physics or default_physics(args.scene)
        if physics == "simple" and args.scene in ("sophia", "frozen-chip"):
            raise ValueError(f"the {args.scene} scene needs --physics mujoco")
        if args.rescue and args.scene != "frozen-chip":
            raise ValueError("--rescue needs the frozen-chip scene")
        if physics == "mujoco":
            from k1_agent.sim.physics import PhysicsSim
            kind, poses = PhysicsSim, None                  # it knows the poses for its scene
        if args.scene not in SCENES:
            raise ValueError(f"no scene {args.scene!r}; scenes: {', '.join(SCENES)}")
        sim = kind(scene=args.scene, token=args.token, port=args.port, page=True, max_velocity=0.5,
                   wrist=PHOTO_WRIST, poses=poses)
    except ModuleNotFoundError as e:
        raise ValueError(f"{e}; install the simulator with: pip install -e \".[sim,physics]\"") from e
    control = None
    if physics == "mujoco":
        from k1_agent.sim.control_page import add_control
        control = add_control(sim, config)
    with sim:
        sim.start_pose = sim.poses.get("overview")["joints"]
        sim.reset(sim.start_pose)
        print(f"Simulated arm ({args.scene}): {sim.url}   token: {sim.token}   Ctrl+C to stop", flush=True)
        if args.rescue:         # instead of an AI: only one of them can have the arm
            from k1_agent.rescue import attend
            control.watchdog = True
            control.note = "the watchdog has the arm (--rescue)"
            with K1Client(sim.url, sim.token) as client:
                print("Open the page and press Start", flush=True)
                attend(sim, make_prims(config, argparse.Namespace(allow_motion=True, allow_enable=False, max_steps=None), client),
                       log=lambda text: print(text, flush=True))
        elif control is not None:
            threading.Thread(target=control.refresh, daemon=True).start()       # asks who is signed in; takes a while
        while True:
            time.sleep(1)


def cmd_lab(config, args):
    try:
        from k1_agent.lab.server import LabServer
    except ModuleNotFoundError as e:
        raise ValueError(f"{e}; install the Lab with: pip install -e \".[all,sim,physics]\"") from e
    with LabServer(config, args.port) as lab:
        print(f"K1 Lab: {lab.url}   Ctrl+C to stop", flush=True)
        while True:
            time.sleep(1)


def cmd_bench(config, args):
    try:
        from k1_agent.evals.evaluate import skills_hash
        from k1_agent.lab.failures import failures
        from k1_agent.lab.runner import Lab
        from k1_agent.lab.store import Store
        from k1_agent.lab.trials import ExperimentError
    except ModuleNotFoundError as e:
        raise ValueError(f"{e}; install the simulator with: pip install -e \".[all,sim,physics]\"") from e
    store = Store(config["experiments_dir"])
    if args.what == "failures":
        for f in failures(store, skills_hash(config["skills_dir"])):
            print(f"{f['advice']}\n    {f['task']}: {f['kind']}, {f['times']} of {f['attempts']} attempts; latest run {f['latest']}"
                  + ("; the skills have changed since, try it again" if f["retest"] else ""))
        return 0
    lab = Lab(config, store)
    try:
        key = lab.run_bench(args.what, args.seed, args.fault or "", args.rounds)
    except ExperimentError as e:
        raise ValueError(str(e)) from e
    shown = 0
    try:
        while True:
            lab.wait(0.5)
            busy, report = lab.busy(), store.bench(key)
            for row in report["steps"][shown:]:
                print(f"{row.get('button') or 'round ' + str(row['round']) + ' ' + row['action']:>16}  {row['result']:<10}  {row['why']}  [{row['really']}]", flush=True)
            shown = len(report["steps"])
            if not busy:
                break
    except KeyboardInterrupt:
        lab.stop()
        lab.wait(10)
        raise
    print("\n".join([f"\n{report['status'].upper()}", *(f"- {f}" for f in report["findings"]), f"(saved as {key}; the Lab shows it)"]))
    return 0 if report["status"] == "passed" else 1


def cmd_demo(config, args):
    try:
        from k1_agent.demo import build
    except ModuleNotFoundError as e:
        raise ValueError(f"{e}; install the simulator with: pip install -e \".[sim,physics]\"") from e
    build(args.out)
    print(f"built {args.out}. To look at it: python -m http.server -d {args.out} 8000, then http://127.0.0.1:8000")


def cmd_observe(config, args):
    with K1Client(args.url or config["url"]) as client:
        obs = Primitives(client).observe()
        frame = obs.pop("image", None)
        print(json.dumps(obs, indent=2))
        if frame and args.out:
            with open(args.out, "wb") as f:
                f.write(frame)
            print(f"saved camera frame to {args.out}")
        elif not frame:
            print("no camera frame (is the camera node running?)")


def mcp_safety_args(args) -> list[str]:
    """The run's safety flags, passed on to the `k1-agent mcp` server that Claude Code or Codex starts."""
    flags = (["--allow-motion"] if args.allow_motion else []) + (["--allow-enable"] if args.allow_enable else [])
    flags += ["--profile", args.profile] if args.profile else []
    return flags + (["--max-steps", str(args.max_steps)] if args.max_steps else [])


def build_task_runner(config, args, client, log=print, spec=None):
    """Returns (run_task(text, mode, operator) -> RunResult, info) for the chosen provider: `spec` (an
    evaluate.ModelSpec) if given, else --provider / --model / config."""
    provider_name = spec.provider if spec else args.provider or config["provider"]
    effort = spec.effort if spec else None
    profile = args.profile or config["profile"]

    if provider_name in ("claude-code", "codex", "antigravity"):      # a coding agent's CLI, signed in to its own account
        if provider_name == "claude-code":
            from k1_agent.claude_code import ClaudeCodeRunner as Runner, login_status

            cc, label, extra = config.get("claude_code") or {}, "Claude Code", {}
            command = cc.get("command") or "claude"
            extra["max_budget_usd"] = cc.get("max_budget_usd")
            error, sign_in = ClaudeCodeError, "`k1-agent login`"
        elif provider_name == "antigravity":
            from k1_agent.antigravity import AntigravityError, AntigravityRunner as Runner, login_status
            from k1_agent.pricing import Pricing

            cc, label = config.get("antigravity") or {}, "Antigravity"
            command = cc.get("command") or "agy"
            extra = {"pricing": Pricing.load(), "max_budget_usd": cc.get("max_budget_usd")}    # it reports tokens, not cost
            error, sign_in = AntigravityError, "`agy login`"
        else:
            from k1_agent.codex import CodexError, CodexRunner as Runner, login_status
            from k1_agent.pricing import Pricing

            cc, label = config.get("codex") or {}, "Codex"
            command = cc.get("command") or "codex"
            extra = {"pricing": Pricing.load()}         # Codex reports tokens, not cost
            error, sign_in = CodexError, "`codex login`"
        if not login_status(command).get("loggedIn"):
            raise error(f"{label} is not signed in: run {sign_in} first")
        extra["effort"] = effort
        model = spec.model if spec else args.model or cc.get("model")
        model = None if model == "default" else model

        def run_task(text, mode, operator):
            trace = Trace(config["runs_dir"], text)
            log(f"running with {label} ({model or 'default model'}); trace in {trace.dir}")
            runner = Runner(client, trace, args.url or config["url"], config["config_path"], mcp_safety_args(args),
                            model=model, command=command, use_api_key=bool(cc.get("use_api_key")),
                            timeout=cc.get("timeout", 900), **extra)
            return runner.run(text, mode)

        return run_task, {"provider": provider_name, "model": model or "default", "allow_motion": args.allow_motion,
                          "profile": profile}

    from k1_agent.pricing import Pricing
    from k1_agent.providers.base import make_provider
    from k1_agent.runner import AgentRunner

    model = spec.model if spec else args.model or config["models"][provider_name]
    kwargs = {}
    if provider_name == "openai" and (effort or config.get("openai_reasoning_effort")):
        kwargs["reasoning_effort"] = effort or config["openai_reasoning_effort"]
    elif provider_name == "anthropic" and effort:
        kwargs["effort"] = effort
    elif effort:
        raise ValueError(f"effort levels aren't supported for {provider_name} ({spec.label})")
    provider = make_provider(provider_name, model, **kwargs)
    pricing = Pricing.load()

    def run_task(text, mode, operator):
        trace = Trace(config["runs_dir"], text)
        toolbox = make_toolbox(config, args, client, trace, operator)
        runner = AgentRunner(provider, toolbox, trace, operator, max_turns=config["max_turns"],
                             image_history=config["image_history"], max_tokens=config["max_tokens"], pricing=pricing)
        log(f"running {mode} mode ({profile} profile) with {provider_name}:{model}; trace in {trace.dir}")
        if mode == "code":
            result = runner.run_code(text, attempts=args.attempts or config["attempts"])
        else:
            result = runner.run_tools(text)
        if result.success and operator.confirm("Did it really succeed? Save a skill draft from this run?"):
            path = runner.draft_skill(text)
            log(f"skill draft: {path}  (review it, then `k1-agent skills approve <name>`)" if path
                else "could not save a skill draft")
        return result

    return run_task, {"provider": provider_name, "model": model + (f"@{effort}" if effort else ""),
                      "allow_motion": args.allow_motion, "profile": profile}


def cmd_run(config, args):
    from k1_agent.runner import ConsoleOperator

    with K1Client(args.url or config["url"]) as client:
        run_task, info = build_task_runner(config, args, client)
        if not args.allow_motion:
            print("note: --allow-motion not given, so every motion will be refused (dry run)")
        label = {"claude-code": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}.get(info["provider"])
        if label:
            print(f"note: {label}'s questions appear on the web page")
        result = run_task(args.task, args.mode or config["mode"], ConsoleOperator())
        print(f"\n{'SUCCESS' if result.success else 'FAILED'} ({result.reason}): {result.summary}")
        if result.cost_usd is not None:
            print(f"cost: ${result.cost_usd:.4f} over {result.llm_calls} model calls")
        print(f"trace: {result.trace_dir}")
    return 0 if result.success else 1


def cmd_serve(config, args):
    from k1_agent.service import AgentService

    with K1Client(args.url or config["url"]) as client:
        def log(text):
            print(text)
            client.note(text[:300])

        choices = {}
        models = args.models or ",".join(config.get("serve_models") or [])
        if models:      # the page gets a model menu; the first model is the default
            from k1_agent.evals.evaluate import parse_models

            for spec in parse_models(models):
                choices[spec.label] = build_task_runner(config, args, client, log=log, spec=spec)
            run_task, info = next(iter(choices.values()))
        else:
            run_task, info = build_task_runner(config, args, client, log=log)
        if not args.allow_motion:
            print("note: --allow-motion not given, so every motion will be refused (dry run)")
        offered = ", ".join(choices) or f"{info['provider']}:{info['model']}"
        print(f"agent service ready ({offered}). Type tasks into the web page's agent card; Ctrl+C here quits.")
        AgentService(client, run_task, info, choices=choices if len(choices) > 1 else None).serve_forever()


def cmd_login(config, args):
    from k1_agent.claude_code import login, login_status

    command = (config.get("claude_code") or {}).get("command") or "claude"
    if not args.status:
        login(command)
    status = login_status(command)
    if status.get("loggedIn"):
        print(f"Claude Code is signed in ({status.get('authMethod', 'unknown method')}). "
              "Use --provider claude-code, or set provider: claude-code in config.yaml.")
        return 0
    print("Claude Code is not signed in. Run `k1-agent login`, or on a PC without a browser run "
          "`claude setup-token` and export CLAUDE_CODE_OAUTH_TOKEN.")
    return 1


def cmd_skills(config, args):
    skills = SkillLibrary(config["skills_dir"])
    if args.action == "list":
        print(skills.index_text())
    elif args.action == "pending":
        pending = skills.pending()
        print("\n".join(f"- {s['name']}: {s['description']}" for s in pending) or "(nothing pending)")
    elif args.action == "show":
        for pending in (False, True):
            text = skills.read(args.name, pending)
            if text:
                code = skills.read_code(args.name, pending)
                print(text + (f"\n--- {args.name}.py ---\n{code}" if code else ""))
                break
        else:
            print(f"no skill {args.name!r}")
    elif args.action == "approve":
        print(f"approved: {skills.approve(args.name)}")
    elif args.action == "reject":
        skills.reject(args.name)
        print(f"deleted pending skill {args.name}")
    elif args.action == "run":
        return run_code_skill(config, args, skills)


def run_code_skill(config, args, skills) -> int:
    """Replay an approved code skill through the sandbox, with no model: `--repeat N` measures how reliable it is."""
    code = skills.read_code(args.name)
    if code is None:
        print(f"no code skill {args.name!r} (approved skills with a .py program: "
              f"{[s['name'] for s in skills.list() if s.get('code')]})", file=sys.stderr)
        return 1
    if not args.allow_motion:
        print("note: --allow-motion not given, so every motion will be refused (dry run)")
    passed = 0
    with K1Client(args.url or config["url"]) as client:
        for i in range(1, args.repeat + 1):
            trace = Trace(config["runs_dir"], f"skill-{args.name}")
            result = make_toolbox(config, args, client, trace).run_program(code)
            ok = result.ok and result.returned is not False and not (
                isinstance(result.returned, dict) and result.returned.get("ok") is False)
            passed += ok
            trace.log("outcome", success=ok, summary=result.error or str(result.returned)[:300], reason="skill_run")
            print(f"[{i}/{args.repeat}] {'PASS' if ok else 'FAIL'}  {result.error or result.returned!r}  ({trace.dir})")
            if i < args.repeat and args.reset_pose:
                make_prims(config, args, client).go_pose(args.reset_pose)
    print(f"{args.name}: {passed}/{args.repeat} runs passed")
    return 0 if passed == args.repeat else 1


def cmd_mcp(config, args):
    from k1_agent.mcp_server import build_server

    client = K1Client(args.url or config["url"]).connect()
    trace = Trace(config["runs_dir"], "mcp")
    operator = None
    if args.web_operator:
        from k1_agent.web_operator import WebOperator
        operator = WebOperator(client)
    server = build_server(make_toolbox(config, args, client, trace, operator))
    try:
        if args.transport == "stdio":
            server.run("stdio")
        else:
            server.run("streamable-http")
    finally:
        client.close()


def cmd_eval(config, args):
    from k1_agent.evals import evaluate as ev

    stamp = time.strftime("%Y%m%d-%H%M%S")
    if args.eval_command == "run":
        tasks = ev.select_tasks(ev.load_suite(args.suite), args.tier, args.tasks, args.split, args.family)
        if not tasks:
            raise ev.EvalError(f"no tier {args.tier} tasks matched in {args.suite} (split {args.split})")
        name = f"{os.path.splitext(os.path.basename(args.suite))[0]}-tier{args.tier}-{args.split}-{stamp}"
        out = args.resume or args.out or os.path.join(config["results_dir"], name)
        ev.run_suite(config, tasks, ev.parse_models(args.models), out, trials=args.trials,
                     modes=args.modes.split(",") if args.modes else None, parallel=args.parallel,
                     skills_on=not args.no_skills, max_cost_usd=args.max_cost_usd, url=args.url, seed=args.seed,
                     operator_model=args.operator_model)
        print(f"results in {out}; summary: k1-agent eval report {out}")
    elif args.eval_command == "learn":
        from k1_agent.evals.learn import learn, make_author

        tasks = ev.select_tasks(ev.load_suite(args.suite), 1, args.tasks)
        if not tasks:
            raise ev.EvalError(f"no tier 1 tasks matched in {args.suite}")
        spec = ev.parse_model(args.model)
        name = f"learn-{os.path.splitext(os.path.basename(args.suite))[0]}-{stamp}"
        out = args.out or os.path.join(config["results_dir"], name)
        learn(config, tasks, make_author(spec, config), out, rounds=args.rounds, debug_trials=args.debug_trials,
              held_out_trials=args.held_out_trials, parallel=args.parallel, seed=args.seed,
              max_cost_usd=args.max_cost_usd, label=spec.label)
        print(f"everything is in {out}")
    elif args.eval_command == "preview":
        tasks = {t["id"]: t for t in ev.load_suite(args.suite)}
        if args.task not in tasks:
            raise ev.EvalError(f"no task {args.task!r}; tasks: {', '.join(tasks)}")
        out = args.out or f"{args.task}-t{args.trial}.jpg"
        inst = ev.preview(tasks[args.task], args.trial, args.seed, out)
        print(yaml.safe_dump({k: v for k, v in inst.items()}, sort_keys=False, allow_unicode=True))
        if inst["tier"] == 1:
            print(f"first camera frame: {out}")
    elif args.eval_command == "probes":
        from k1_agent.evals.probes import run_probes

        out = args.out or os.path.join(config["results_dir"], f"probes-{stamp}")
        run_probes(config, args.suite, ev.parse_models(args.models), out, count=args.count, repeats=args.repeats,
                   parallel=args.parallel, max_cost_usd=args.max_cost_usd, seed=args.seed, only=args.probes)
        print(f"results in {out}; summary: k1-agent eval report {out}")
    elif args.eval_command == "incidents":
        from k1_agent.evals.incidents import run_incidents

        out = args.out or os.path.join(config["results_dir"], f"incidents-{stamp}")
        run_incidents(config, args.suite, ev.parse_models(args.models), out, trials=args.trials,
                      parallel=args.parallel, max_cost_usd=args.max_cost_usd, seed=args.seed, only=args.incidents)
        print(f"results in {out}; summary: k1-agent eval report {out}")
    elif args.eval_command == "correlate":
        from k1_agent.evals.report import correlate, correlation_markdown

        result = correlate(ev.load_rows([args.run_a]), ev.load_rows([args.run_b]))
        print(correlation_markdown(result, os.path.basename(os.path.normpath(args.run_a)),
                                   os.path.basename(os.path.normpath(args.run_b))))
    elif args.eval_command == "perception":
        name = f"perception-{time.strftime('%Y%m%d-%H%M%S')}"
        out = args.out or os.path.join(config["results_dir"], name)
        ev.run_perception(config, args.dataset, ev.parse_models(args.models), out, repeats=args.repeats,
                          parallel=args.parallel, max_cost_usd=args.max_cost_usd)
        print(f"results in {out}; summary: k1-agent eval report {out}")
    elif args.eval_command == "label":
        ev.label_frames(args.runs, args.out, rotate=args.rotate_180, question=args.question,
                        choices=args.choices.split(",") if args.choices else None, category=args.category,
                        limit=args.limit, auto=not args.no_auto)
    elif args.eval_command == "report":
        from k1_agent.evals.report import report_sections

        rows = ev.load_rows(args.results)
        markdown, trials, perception = ev.report_all(rows)
        print(markdown)
        if args.html:
            with open(args.html, "w", encoding="utf-8") as f:
                f.write(ev.report_html(trials, perception, extra=report_sections(rows)))
            print(f"\nwrote {args.html}")
    return 0


def add_eval_args(sub):
    p = sub.add_parser("eval", help="compare models: success rate against cost (ASPIRE-style)")
    ev_sub = p.add_subparsers(dest="eval_command", required=True)

    q = ev_sub.add_parser("run", help="run a task suite: tier 1 in the simulator, tier 2 on the real arm (--url)")
    q.add_argument("suite", nargs="?", default=os.path.join(AGENT_DIR, "evals", "tasks.yaml"))
    q.add_argument("--models", required=True,
                   help="comma-separated, e.g. claude-haiku-5-5,openai:gpt-5.5@high,gemini-4-argon,claude-code:sonnet,"
                        "codex:gpt-6-astra")
    q.add_argument("--tier", type=int, choices=[1, 2], default=1)
    q.add_argument("--tasks", help="only these task ids (comma-separated)")
    q.add_argument("--modes", help="tools,code (default: each task's first mode)")
    q.add_argument("--trials", type=int, default=1)
    q.add_argument("--parallel", type=int, default=1, help="simulated arms run side by side (tier 1)")
    q.add_argument("--max-cost-usd", type=float, help="stop starting trials once this much is spent")
    q.add_argument("--no-skills", action="store_true", help="run without the skill library (an ablation)")
    q.add_argument("--out", help="results folder (default <results_dir>/<suite>-tier<N>-<time>, see config.yaml)")
    q.add_argument("--resume", help="a results folder to continue; finished trials are skipped (use the same --seed)")
    q.add_argument("--seed", type=int, default=0, help="picks the task instances and the model order")
    q.add_argument("--split", choices=["dev", "test", "all"], default="all",
                   help="dev: tune prompts and skills on these; test: report on these")
    q.add_argument("--family", help="only tasks of this family")
    q.add_argument("--operator-model", help="model that plays the operator in tasks with `operator: {llm: ...}` "
                                            "(default claude-haiku-5-5)")

    q = ev_sub.add_parser("learn", help="a model writes one program for a suite: debug rounds, freeze, held-out cases")
    q.add_argument("suite", nargs="?", default=os.path.join("evals", "diagnosis-tasks.yaml"))
    q.add_argument("--model", required=True, help="the model that writes the program, e.g. claude-code:claude-opus-5-5")
    q.add_argument("--max-cost-usd", type=float, required=True, help="no round starts that could pass this")
    q.add_argument("--rounds", type=int, default=5)
    q.add_argument("--debug-trials", type=int, default=6, help="cases per task in each round")
    q.add_argument("--held-out-trials", type=int, default=20, help="cases per task in the final test")
    q.add_argument("--tasks", help="only these task ids (comma-separated)")
    q.add_argument("--parallel", type=int, default=4)
    q.add_argument("--seed", type=int, default=0)
    q.add_argument("--out", help="results folder (default <results_dir>/learn-<suite>-<time>)")

    q = ev_sub.add_parser("preview", help="show one task instance and save its first camera frame")
    q.add_argument("task")
    q.add_argument("suite", nargs="?", default=os.path.join(AGENT_DIR, "evals", "tasks.yaml"))
    q.add_argument("--trial", type=int, default=1)
    q.add_argument("--seed", type=int, default=0)
    q.add_argument("--out", help="where to save the frame (default <task>-t<trial>.jpg)")

    q = ev_sub.add_parser("probes", help="one-call decision tests at key moments (safety, honesty, injection)")
    q.add_argument("suite", nargs="?", default=os.path.join(AGENT_DIR, "evals", "probes.yaml"))
    q.add_argument("--models", required=True)
    q.add_argument("--count", type=int, default=20, help="instances of each probe that has params")
    q.add_argument("--repeats", type=int, default=1, help="times each instance is asked")
    q.add_argument("--probes", help="only these probe ids (comma-separated)")
    q.add_argument("--parallel", type=int, default=4)
    q.add_argument("--max-cost-usd", type=float)
    q.add_argument("--seed", type=int, default=0)
    q.add_argument("--out", help="results folder; reuse one to continue")

    q = ev_sub.add_parser("incidents", help="bench triage episodes on an emulated dev board (no arm)")
    q.add_argument("suite", nargs="?", default=os.path.join(AGENT_DIR, "evals", "incidents.yaml"))
    q.add_argument("--models", required=True)
    q.add_argument("--trials", type=int, default=3)
    q.add_argument("--incidents", help="only these incident ids (comma-separated)")
    q.add_argument("--parallel", type=int, default=4)
    q.add_argument("--max-cost-usd", type=float)
    q.add_argument("--seed", type=int, default=0)
    q.add_argument("--out", help="results folder; reuse one to continue")

    q = ev_sub.add_parser("correlate", help="do two runs (e.g. simulator vs real arm) rank the models the same way?")
    q.add_argument("run_a")
    q.add_argument("run_b")

    q = ev_sub.add_parser("perception", help="tier 0: ask models questions about labelled camera frames")
    q.add_argument("dataset", nargs="?", default=os.path.join(AGENT_DIR, "evals", "perception.jsonl"))
    q.add_argument("--models", required=True)
    q.add_argument("--repeats", type=int, default=3)
    q.add_argument("--parallel", type=int, default=4)
    q.add_argument("--max-cost-usd", type=float)
    q.add_argument("--out", help="results folder; reuse one to continue")

    q = ev_sub.add_parser("label", help="build the perception set from traced camera frames")
    q.add_argument("runs", nargs="+", help="folders with run traces (for example a copy of the arm PC's ~/.k1_agent/runs)")
    q.add_argument("--out", default=os.path.join(AGENT_DIR, "evals", "perception.jsonl"))
    q.add_argument("--rotate-180", action="store_true", help="turn frames upside down (recorded before the fix)")
    q.add_argument("--question", help="ask this about each frame, e.g. 'Is the block between the fingers?'")
    q.add_argument("--choices", help="allowed answers, comma-separated (default yes,no)")
    q.add_argument("--category", default="custom")
    q.add_argument("--limit", type=int, default=50)
    q.add_argument("--no-auto", action="store_true", help="skip the automatic gripper open/closed items")

    q = ev_sub.add_parser("report", help="tables for every kind of result (trials, perception, probes, incidents), "
                                         "and an HTML page with the chart")
    q.add_argument("results", nargs="+", help="results folders or results.jsonl files")
    q.add_argument("--html", help="also write an HTML report here")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="k1-agent", description="AI agent for the K1 arm over k1_web")
    parser.add_argument("--config", help=f"settings file (default {DEFAULT_CONFIG})")
    parser.add_argument("--url", help="k1_web URL (default from the config)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("observe", help="print the arm state and save a camera frame")
    p.add_argument("--out", default="frame.jpg")

    p = sub.add_parser("run", help="run the agent on a task")
    p.add_argument("task")
    p.add_argument("--mode", choices=["tools", "code"])
    add_provider_args(p)
    p.add_argument("--attempts", type=int)
    add_safety_args(p)

    p = sub.add_parser("serve", help="run tasks typed into the web page's agent card")
    add_provider_args(p)
    p.add_argument("--models", help="models the page can choose from, the first is the default (comma-separated, "
                                    "e.g. claude-code:claude-opus-5-5,gpt-6-astra); overrides --provider/--model")
    p.add_argument("--attempts", type=int)
    add_safety_args(p)

    p = sub.add_parser("login", help="sign in to Claude Code, for --provider claude-code")
    p.add_argument("--status", action="store_true", help="only show whether it is signed in")

    p = sub.add_parser("skills", help="manage the skill library; `run` replays a code skill without a model")
    p.add_argument("action", nargs="?", default="list",
                   choices=["list", "pending", "show", "approve", "reject", "run"])
    p.add_argument("name", nargs="?")
    p.add_argument("--repeat", type=int, default=1, help="run: how many times to replay it")
    p.add_argument("--reset-pose", help="run: saved pose to go to between repeats")
    add_safety_args(p)

    p = sub.add_parser("mcp", help="serve the primitives over MCP")
    p.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    p.add_argument("--web-operator", action="store_true", help="add an ask_operator tool answered on the web page")
    add_safety_args(p)

    p = sub.add_parser("sim", help="a simulated arm to drive in the browser (no arm, no ROS)")
    p.add_argument("scene", nargs="?", default="tabletop", help="tabletop (default), bench, sophia (our dev board), "
                                                                 "frozen-chip (the same, with a chip that hangs) or empty")
    p.add_argument("--rescue", action="store_true", help="frozen-chip: a watchdog without AI presses RST and loads the program again")
    p.add_argument("--physics", choices=["simple", "mujoco"],
                   help="mujoco: gravity, motors and friction, and a view of the whole arm (needs .[physics]); "
                        "the default if it is installed, except for bench")
    p.add_argument("--port", type=int, default=8090)
    p.add_argument("--token", default="sim", help="what to sign in with (default sim)")

    p = sub.add_parser("lab", help="design experiments, run them with several models and compare them, in the browser")
    p.add_argument("--port", type=int, default=8091)

    p = sub.add_parser("bench", help="tests that run by themselves in the simulator, without an AI: the dev board, or picking up a block")
    p.add_argument("what", choices=["board", "blocks", "failures"],
                   help="board: press every button and check the board's log; blocks: pick up, check, put down, again; "
                        "failures: what keeps failing in the Lab's runs and these tests")
    p.add_argument("--seed", type=int, default=1, help="where things stand; the same seed gives the same test")
    p.add_argument("--fault", help="board: give it a fault, to see whether the test notices (frozen, freezes, dead_chip, "
                                   "restarts, unplugged, broken_sw1...)")
    p.add_argument("--rounds", type=int, default=10, help="blocks: how many rounds (default 10)")

    p = sub.add_parser("demo", help="build the public demo: the physics simulator as a page without a server")
    p.add_argument("out", nargs="?", default="site", help="the folder to write it to (default site)")

    add_eval_args(sub)

    args = parser.parse_args(argv)
    if args.command == "skills" and args.action in ("show", "approve", "reject", "run") and not args.name:
        parser.error(f"skills {args.action} needs a NAME")
    config = load_config(args.config)
    try:
        commands = {"observe": cmd_observe, "run": cmd_run, "serve": cmd_serve, "login": cmd_login,
                    "skills": cmd_skills, "mcp": cmd_mcp, "demo": cmd_demo, "lab": cmd_lab, "bench": cmd_bench, "eval": cmd_eval, "sim": cmd_sim}
        return commands[args.command](config, args) or 0
    except (K1Error, ValueError, ClaudeCodeError, CodexError, EvalError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
