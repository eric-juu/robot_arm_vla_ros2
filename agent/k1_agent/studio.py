"""
What `k1-agent sim` adds to the control page so that nothing needs a second terminal: a scene menu, "Connect AI", and
an Experiments tab. Works on a k1_agent.physics.PhysicsSim; everything here is served by that same local server, to
this computer's browser only (sim.LocalOnly).

The AI part is the ordinary agent service (`k1-agent serve`), running inside this process. Signing in with a Claude or
ChatGPT account is done by Claude Code's or Codex's own command, which opens the provider's page: this program never
sees the password or the login. API keys typed on the page stay in this process's memory until it ends.
"""
import argparse
import os
import re
import shutil
import subprocess
import threading
import time

from k1_agent import experiments as ex
from k1_agent.client import K1Client
from k1_agent.service import AgentService

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "studio")
SCENES = {"tabletop": "Blocks", "sophia": "Sophia Lake board", "empty": "Empty table"}
LOGIN_TIMEOUT = 600
ACCOUNTS = {
    "claude-code": {"label": "Claude account", "command": "claude", "login": ["auth", "login"],
                    "models": ["sonnet", "opus", "haiku"], "install": "https://claude.com/claude-code"},
    "codex": {"label": "ChatGPT account", "command": "codex", "login": ["login"],
              "models": ["default"], "install": "https://github.com/openai/codex"},
}
KEYS = {"anthropic": ("Anthropic", "ANTHROPIC_API_KEY"), "openai": ("OpenAI", "OPENAI_API_KEY"),
        "gemini": ("Google Gemini", "GEMINI_API_KEY")}


class Busy(Exception):
    pass


class Ai:
    """The accounts and keys, and the agent service that uses them."""

    def __init__(self, sim, config: dict):
        self.sim, self.config = sim, config
        self.args = argparse.Namespace(url=sim.url, provider=None, model=None, profile=None, allow_motion=True,
                                       allow_enable=False, max_steps=None, attempts=None)
        self.accounts = {name: {"installed": False, "connected": False, "detail": "checking…"} for name in ACCOUNTS}
        self.client: K1Client | None = None
        self.service = None
        self.choices: dict = {}
        self.error = ""
        self.turn = threading.Lock()            # one task at a time, from the prompt box or an experiment
        self._refreshing = threading.Lock()
        self._logins: dict[str, dict] = {}      # provider -> {"process", "url"}

    def command(self, provider: str) -> str:
        return (self.config.get(provider.replace("-", "_")) or {}).get("command") or ACCOUNTS[provider]["command"]

    def refresh(self):
        """Look at who is signed in, and offer the page their models."""
        from k1_agent import claude_code, codex
        from k1_agent.cli import build_task_runner
        from k1_agent.evaluate import parse_model

        with self._refreshing:
            wanted, problems = [], []
            for provider, module in (("claude-code", claude_code), ("codex", codex)):
                state = {"installed": bool(shutil.which(self.command(provider))), "connected": False, "detail": ""}
                if state["installed"]:
                    try:
                        status = module.login_status(self.command(provider))
                        state["connected"] = bool(status.get("loggedIn"))
                        plan = status.get("subscriptionType") or status.get("method")
                        state["detail"] = f"{plan} plan" if state["connected"] and provider == "claude-code" and plan \
                            else ""
                    except Exception as e:
                        state["detail"] = str(e)[:200]
                self.accounts[provider] = state
                if state["connected"]:
                    own = (self.config.get(provider.replace("-", "_")) or {}).get("model")
                    models = ACCOUNTS[provider]["models"]
                    wanted += [f"{provider}:{m}" for m in ([own] if own and own not in models else []) + models]
            wanted += [f"{p}:{self.config['models'][p]}" for p, (_, name) in KEYS.items()
                       if os.environ.get(name) and p in self.config["models"]]
            choices = {}
            for label in wanted:
                try:
                    choices[label] = self.choices.get(label) or build_task_runner(
                        self.config, self.args, self._connect(), log=self._log, spec=parse_model(label))
                except Exception as e:
                    problems.append(f"{label}: {e}")
            self.error = "; ".join(problems)[:300]
            self.choices.clear()
            self.choices.update(choices)
            if choices:
                self._serve()

    def _log(self, text: str):
        if self.client is not None:
            self.client.note(text[:300])

    def _connect(self) -> K1Client:
        if self.client is None:
            self.client = K1Client(self.sim.url, self.sim.token).connect()
        return self.client

    def _serve(self):
        if self.service is not None:
            if not self.turn.locked():
                self.service.set_status("idle")         # tells the page about the new list
            return
        ai = self

        class Service(AgentService):
            def handle(self, prompt):
                if not ai.turn.acquire(blocking=False):
                    self.client.note("not started: an experiment is running")
                    return None
                try:
                    return super().handle(prompt)
                finally:
                    ai.turn.release()

        run_task, info = next(iter(self.choices.values()))
        self.service = Service(self.client, run_task, info, choices=self.choices)

        def serve():
            try:
                self.service.serve_forever()
            except Exception as e:                      # the server is shutting down, or the connection broke
                self.error = f"the AI service stopped: {e}"
                self.client = self.service = None
                self.choices.clear()

        threading.Thread(target=serve, daemon=True).start()

    def run(self, model: str, prompt: str):
        """One task for an experiment, whose caller holds `turn`. Returns the RunResult, or None after an error."""
        if self.service is None:
            raise ex.ExperimentError("no AI is connected; press Connect AI first")
        return AgentService.handle(self.service, {"text": prompt, "mode": "tools", "model": model})

    # ---- signing in ----

    def login(self, provider: str):
        if provider not in ACCOUNTS:
            raise ex.ExperimentError("unknown account")
        program = shutil.which(self.command(provider))
        if not program:
            raise ex.ExperimentError(f"{self.command(provider)} is not installed: {ACCOUNTS[provider]['install']}")
        if provider in self._logins:
            return
        process = subprocess.Popen([program, *ACCOUNTS[provider]["login"]], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                   errors="replace")
        login = self._logins[provider] = {"process": process, "url": ""}
        timer = threading.Timer(LOGIN_TIMEOUT, process.kill)
        timer.daemon = True
        timer.start()

        def follow():
            for line in process.stdout:
                found = re.search(r"https://[^\s\x1b\x07\"'<>]+", line)
                if found and not login["url"]:
                    login["url"] = found.group(0)       # in case the browser didn't open by itself
            process.wait()
            timer.cancel()
            self._logins.pop(provider, None)
            self.refresh()

        threading.Thread(target=follow, daemon=True).start()

    def cancel_login(self, provider: str):
        login = self._logins.get(provider)
        if login:
            login["process"].kill()

    def set_key(self, provider: str, key: str):
        if provider not in KEYS:
            raise ex.ExperimentError("unknown provider")
        name, key = KEYS[provider][1], key.strip()
        if key and not re.fullmatch(r"[\x21-\x7e]{10,400}", key):
            raise ex.ExperimentError("that doesn't look like an API key")
        if key:
            os.environ[name] = key
        else:
            os.environ.pop(name, None)
        for label in [c for c in self.choices if c.startswith(provider + ":")]:
            del self.choices[label]                     # so that it is made again with the new key
        self.refresh()

    def state(self) -> dict:
        return {"accounts": [{"id": p, "label": ACCOUNTS[p]["label"], "install": ACCOUNTS[p]["install"],
                              **self.accounts[p], "signing_in": p in self._logins,
                              "url": self._logins.get(p, {}).get("url", "")} for p in ACCOUNTS],
                "keys": [{"id": p, "label": label, "set": bool(os.environ.get(name))}
                         for p, (label, name) in KEYS.items()],
                "models": list(self.choices), "error": self.error}


class Runner:
    """Runs one experiment at a time, or replays one trial, in the background."""

    def __init__(self, sim, ai: Ai, store: ex.Store):
        self.sim, self.ai, self.store = sim, ai, store
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self.now: dict = {"state": "idle"}

    def busy(self) -> bool:
        return self.now["state"] == "running"

    def _start(self, now: dict, work):
        with self._lock:
            if self.busy() or not self.ai.turn.acquire(blocking=False):
                raise Busy("something is already running; stop it or wait for it to finish")
            self._cancel.clear()
            self.now = {"state": "running", "rows": [], **now}

        def body():
            end = {"state": "idle"}
            try:
                end.update(work() or {})
            except Exception as e:
                end["error"] = str(e)[:300] or type(e).__name__
            finally:
                self.ai.turn.release()
                self.now = end

        threading.Thread(target=body, daemon=True).start()

    def cancel(self):
        self._cancel.set()
        if self.busy() and self.now.get("live"):
            self.sim.controller.stop()
            if self.ai.client is not None:
                self.ai.client.request_stop()

    def run(self, spec: dict):
        if spec["who"] == "ai" and spec["model"] not in self.ai.choices:
            raise ex.ExperimentError("choose an AI that is connected" if self.ai.choices else
                                     "no AI is connected; press Connect AI first")
        live = spec["who"] == "ai"
        self._start({"name": spec["name"], "trials": spec["trials"], "live": live},
                    lambda: self._run_ai(spec) if live else self._run_practice(spec))

    def _finish(self, spec, rows, note="") -> dict:
        if not rows:
            return {"error": note or "stopped before the first trial ended"}
        if not note and len(rows) < spec["trials"]:
            note = f"stopped after {len(rows)} of {spec['trials']} trials"
        return {"result": self.store.add_result(spec, rows, note)}

    def _run_practice(self, spec: dict) -> dict:
        rows = ex.run_practice(spec, self.now["rows"].append, self._cancel.is_set)
        return self._finish(spec, rows)

    def _run_ai(self, spec: dict) -> dict:
        rows, note = self.now["rows"], ""
        self._show_scene(spec["scene"])
        self.ai.client.clear_stopped()
        for trial in range(spec["trials"]):
            if self._cancel.is_set():
                break
            change = ex.sample(spec, trial)
            self.sim.reset(self.sim.start_pose, change=change)
            if self._cancel.is_set() or self.ai.client.stopped:     # STOP was pressed between two trials
                break
            began = time.monotonic()
            result = self.ai.run(spec["model"], spec["prompt"])
            if result is None or result.reason in ("error", "stopped"):     # says nothing about the model
                stopped = result is not None and result.reason == "stopped"
                note = f"stopped during trial {trial + 1}" if stopped or self._cancel.is_set() else \
                    f"trial {trial + 1} broke off: {result.summary if result else 'see the agent log'}"[:300]
                break
            with self.sim._lock:
                verdict = ex.judge(self.sim.world, spec)
            rows.append({"trial": trial, "change": change, **verdict, "claimed": result.success,
                         "summary": result.summary[:500], "seconds": round(time.monotonic() - began),
                         "cost_usd": result.cost_usd})
        return self._finish(spec, rows, note)

    def _show_scene(self, scene: str):
        if self.sim._loaded != scene:
            self.sim.switch_scene(scene)

    def replay(self, result: dict, trial: int):
        spec = result["experiment"]
        row = next((r for r in result["rows"] if r["trial"] == trial), None)
        if row is None or spec["who"] == "ai":
            raise ex.ExperimentError("only trials without an AI can be replayed")

        def work():
            self._show_scene(spec["scene"])
            self.sim.reset(self.sim.start_pose, change=row["change"])
            with self.sim._lock:
                script = ex.make_script(self.sim.world, spec)
            finished = self.sim.play(script)
            with self.sim._lock:
                return {"replayed": ex.judge(self.sim.world, spec)["outcome"] if finished else "stopped"}

        self._start({"name": f"{spec['name']}, trial {trial + 1}", "live": True, "replay": True}, work)

    def switch(self, scene: str):
        if scene not in SCENES:
            raise ex.ExperimentError("no such scene")
        self._start({"name": SCENES[scene], "live": True, "replay": True}, lambda: self.sim.switch_scene(scene))


def add_studio(sim, config: dict) -> Runner:
    """Put the studio on `sim`'s page. Call before sim.start(); call .ai.refresh() after it."""
    from fastapi import HTTPException, Request
    from fastapi.responses import FileResponse, JSONResponse

    store = ex.Store(config["experiments_dir"])
    ai = Ai(sim, config)
    runner = Runner(sim, ai, store)
    app = sim.app

    def guard(request: Request):
        if app.state.token_role(request) != "human":
            raise HTTPException(status_code=401, detail="not signed in")

    def answer(work) -> JSONResponse:
        try:
            return JSONResponse(work() or {"ok": True})
        except (ex.ExperimentError, Busy) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def body(request: Request) -> dict:
        guard(request)
        try:
            data = await request.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="expected a JSON object")
        return data

    from starlette.concurrency import run_in_threadpool

    @app.get("/studio/{name}.{kind}")
    async def asset(name: str, kind: str):
        if f"{name}.{kind}" not in ("studio.js", "studio.css"):
            raise HTTPException(status_code=404)
        return FileResponse(os.path.join(ASSETS, f"{name}.{kind}"), headers={"Cache-Control": "no-cache"})

    @app.get("/studio/state")
    def state(request: Request):
        guard(request)
        return {"scene": sim._loaded, "scenes": SCENES, "ai": ai.state(), "run": runner.now}

    @app.get("/studio/experiments")
    def experiments(request: Request):
        guard(request)
        return {"experiments": store.experiments(), "results": store.results(), "targets": ex.SCENES, "limits": ex.VARY,
                "prompts": ex.PROMPTS, "max_trials": ex.MAX_TRIALS, "max_ai_trials": ex.MAX_AI_TRIALS}

    @app.get("/studio/results/{key}")
    def result(key: str, request: Request):
        guard(request)
        return answer(lambda: store.result(key))

    actions = {
        "scene": lambda d: runner.switch(d.get("scene")),
        "login": lambda d: ai.login(d.get("provider")),
        "cancel-login": lambda d: ai.cancel_login(d.get("provider")),
        "key": lambda d: ai.set_key(d.get("provider"), str(d.get("key") or "")),
        "refresh": lambda d: ai.refresh(),
        "save": lambda d: {"id": store.save(d.get("experiment"), d.get("id"))},
        "delete": lambda d: store.delete("results" if d.get("kind") == "results" else "experiments", d.get("id")),
        "run": lambda d: runner.run(store.experiment(d.get("id"))),
        "cancel": lambda d: runner.cancel(),
        "replay": lambda d: runner.replay(store.result(d.get("id")), d.get("trial")),
    }

    @app.post("/studio/do/{action}")
    async def act(action: str, request: Request):
        data = await body(request)
        if action not in actions:
            raise HTTPException(status_code=404)
        return await run_in_threadpool(answer, lambda: actions[action](data))

    with open(sim._index, encoding="utf-8") as f:
        page = f.read()
    with open(os.path.join(ASSETS, "studio.html"), encoding="utf-8") as f:
        bar, tab = f.read().split("<!-- split -->")
    for mark, new in (("</head>", '  <link rel="stylesheet" href="/studio/studio.css">\n</head>'),
                      ("  <main>", f"{bar}\n  <main>"), ("  </main>", f"  </main>\n{tab}"),
                      ("</body>", '  <script src="/studio/studio.js"></script>\n</body>')):
        if page.count(mark) != 1:
            raise RuntimeError("k1_web's index.html changed; update studio.add_studio")
        page = page.replace(mark, new)
    with open(sim._index, "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    return runner
