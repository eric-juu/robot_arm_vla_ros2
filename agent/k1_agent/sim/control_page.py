"""
What `k1-agent sim` adds to the control page: a scene menu, and the agent service (`k1-agent serve`) running inside this
process, so that typing a task needs no second terminal. Works on a k1_agent.sim.physics.PhysicsSim, for this
computer's browser only (sim.server.LocalOnly). Experiments are the Lab's (k1_agent.lab).
"""
import argparse
import os
import threading

from k1_agent import accounts
from k1_agent.client import K1Client
from k1_agent.service import AgentService

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "control")
SCENES = {"tabletop": "Blocks", "sophia": "Sophia Lake board", "frozen-chip": "Frozen chip", "empty": "Empty table"}


class Ai:
    """The agent service, with the models of `lab_models` whose account is ready."""

    def __init__(self, sim, config: dict):
        self.sim, self.config = sim, config
        self.args = argparse.Namespace(url=sim.url, provider=None, model=None, profile=None, allow_motion=True,
                                       allow_enable=False, max_steps=None, attempts=None)
        self.client: K1Client | None = None
        self.service = None
        self.choices: dict = {}
        self.note = "checking which AIs are signed in…"
        self.watchdog = False                   # k1_agent.rescue has the arm instead of an AI
        self.turn = threading.Lock()            # an AI's task or a scene change, not both

    def refresh(self):
        """Look at who is signed in, and offer the page their models."""
        from k1_agent.cli import build_task_runner
        from k1_agent.evals.evaluate import parse_model

        problems = []
        for offer in accounts.models(self.config, accounts.look(self.config)):
            if not offer["ready"]:
                continue
            try:
                self.choices[offer["model"]] = build_task_runner(self.config, self.args, self._connect(),
                                                                 log=self._log, spec=parse_model(offer["model"]))
            except Exception as e:
                problems.append(f"{offer['model']}: {e}")
        self.note = "; ".join(problems)[:300] if problems else "" if self.choices else \
            "no AI is signed in: run k1-agent login in a terminal, then start this again"
        if self.choices:
            self._serve()

    def _log(self, text: str):
        if self.client is not None:
            self.client.note(text[:300])

    def _connect(self) -> K1Client:
        if self.client is None:
            self.client = K1Client(self.sim.url, self.sim.token).connect()
        return self.client

    def _serve(self):
        ai = self

        class Service(AgentService):
            def handle(self, prompt):
                if not ai.turn.acquire(blocking=False):
                    self.client.note("not started: the scene is changing")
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
                self.note = f"the AI service stopped: {e}"
                self.client = self.service = None
                self.choices.clear()

        threading.Thread(target=serve, daemon=True).start()


def add_control(sim, config: dict) -> Ai:
    """Put the scene menu and the AI on `sim`'s page. Call before sim.start(); call .refresh() after it."""
    from fastapi import HTTPException, Request
    from fastapi.responses import FileResponse, JSONResponse
    from starlette.concurrency import run_in_threadpool

    ai, app = Ai(sim, config), sim.app

    def guard(request: Request):
        if app.state.token_role(request) != "human":
            raise HTTPException(status_code=401, detail="not signed in")

    def switch(scene) -> JSONResponse:
        if scene not in SCENES:
            return JSONResponse({"error": "no such scene"}, status_code=400)
        if not ai.turn.acquire(blocking=False):
            return JSONResponse({"error": "an AI is working; stop it first"}, status_code=400)
        try:
            sim.switch_scene(scene)
        finally:
            ai.turn.release()
        return JSONResponse({"ok": True})

    async def body(request: Request) -> dict:
        guard(request)
        try:
            data = await request.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="expected a JSON object")
        return data

    @app.get("/control/{name}")
    async def asset(name: str):
        if name not in ("control.js", "control.css"):
            raise HTTPException(status_code=404)
        return FileResponse(os.path.join(ASSETS, name), headers={"Cache-Control": "no-cache"})

    @app.get("/control-state")
    def state(request: Request):
        guard(request)
        return {"scene": sim._loaded, "scenes": SCENES, "ai": ai.note,
                "experiment": sim.experiment(), "watchdog": ai.watchdog}

    def begin() -> JSONResponse:
        experiment = sim.experiment()
        if experiment is None:
            return JSONResponse({"error": "this scene has no experiment"}, status_code=400)
        if experiment["phase"] == "ready":              # an AI may already be waiting for it
            sim.start_experiment()
        elif not ai.turn.acquire(blocking=False):
            return JSONResponse({"error": "an AI is working; stop it first"}, status_code=400)
        else:
            try:
                sim.start_experiment()
            finally:
                ai.turn.release()
        return JSONResponse({"ok": True})

    @app.post("/control-start")
    async def start(request: Request):
        guard(request)
        return await run_in_threadpool(begin)

    @app.post("/control-scene")
    async def scene(request: Request):
        return await run_in_threadpool(switch, (await body(request)).get("scene"))

    with open(sim._index, encoding="utf-8") as f:
        page = f.read()
    with open(os.path.join(ASSETS, "control.html"), encoding="utf-8") as f:
        bar = f.read()
    for mark, new in (("</head>", '  <link rel="stylesheet" href="/control/control.css">\n</head>'),
                      ("  <main>", f"{bar}\n  <main>"),
                      ("</body>", '  <script src="/control/control.js"></script>\n</body>')):
        if page.count(mark) != 1:
            raise RuntimeError("k1_web's index.html changed; update control_page.add_control")
        page = page.replace(mark, new)
    with open(sim._index, "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    return ai
