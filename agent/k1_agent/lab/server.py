"""
The Lab's page (`k1-agent lab`): design an experiment, pick models, run it, compare them. It only answers this
computer's own browser (sim.server.LocalOnly) and has no sign-in of its own, because it can't be reached from elsewhere.
"""
import csv
import io
import os
import threading
import time

from k1_agent import accounts
from k1_agent.evals.evaluate import skills_hash
from k1_agent.harnesses import HARNESSES
from k1_agent.lab import benchmark as bm
from k1_agent.lab import coordinator as co
from k1_agent.lab import learning as ln
from k1_agent.lab import trials as tr
from k1_agent.lab.failures import failures
from k1_agent.lab.runner import MAX_ROUNDS, Busy, Lab
from k1_agent.lab.store import PARENTS, Store
from k1_agent.pricing import Pricing
from k1_agent.sim import sophia
from k1_agent.sim.physics import ARM, WRIST
from k1_agent.sim.server import LocalOnly, check_port, free_port

PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "page")
CAMERAS = {"arm": ARM, "wrist": WRIST}


class LabServer:

    def __init__(self, config: dict, port: int | None = None, store: Store | None = None):
        import uvicorn

        self.config = config
        self.store = store or Store(config["experiments_dir"])
        self.lab = Lab(config, self.store)
        self.accounts: dict | None = None               # None while looking
        self.port = free_port() if port is None else check_port(port)
        self.url = f"http://127.0.0.1:{self.port}"
        self._server = uvicorn.Server(uvicorn.Config(self._app(), host="127.0.0.1", port=self.port, log_level="warning"))

    def __enter__(self):
        threading.Thread(target=self._server.run, daemon=True).start()
        deadline = time.monotonic() + 10
        while not self._server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        if not self._server.started:
            raise RuntimeError("the Lab's page did not start")
        threading.Thread(target=self.look, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.lab.stop()                                 # ends an AI's session too, instead of leaving it running
        self.lab.wait(8)
        self._server.should_exit = True

    def look(self):
        self.accounts = accounts.look(self.config)

    def state(self) -> dict:
        found = self.accounts
        return {"lab": self.lab.state(), "accounts": found, "models": accounts.models(self.config, found) if found else None}

    def start(self, data: dict) -> dict:
        spec = tr.check(data.get("experiment"))
        self._check_ready(spec["models"])
        return {"id": self.lab.run(spec)}

    def start_suite(self, data: dict) -> dict:
        suite = tr.check_suite(data.get("experiment"))
        self._check_ready(suite["models"])
        return {"id": self.lab.run_suite(suite)}

    def start_learning(self, data: dict) -> dict:
        spec = ln.check(data.get("learning"))
        self._check_ready(spec["models"])
        return {"id": self.lab.run_learning(spec)}

    def plan_benchmark(self, data: dict) -> dict:
        """What it comes to, or an error: before anybody pays for it."""
        return bm.plan(data.get("benchmark"), Pricing.load())

    def start_benchmark(self, data: dict) -> dict:
        spec = self.plan_benchmark(data)["spec"]
        self._check_ready([m for m in spec["models"] if m != bm.NO_AI])
        return {"id": self.lab.run_benchmark(spec)}

    def start_job(self, data: dict) -> dict:
        spec = co.check(data.get("job"))
        self._check_ready([spec["model"], spec["teacher"]])
        return {"id": self.lab.run_job(spec)}

    def _check_ready(self, models: list[str]):
        found = self.accounts
        for model in models:
            if model not in tr.BASELINES:
                account = (found or {}).get(model.split(":")[0])
                if account is None or not account["ready"]:
                    raise tr.ExperimentError(f"{model} isn't ready: {account['detail'] if account else 'still checking the accounts'}")

    def _app(self):
        from fastapi import FastAPI, HTTPException, Request
        from fastapi.responses import FileResponse, JSONResponse, Response
        from starlette.concurrency import run_in_threadpool

        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        app.add_middleware(LocalOnly, port=self.port)
        store, lab = self.store, self.lab

        def answer(work) -> JSONResponse:
            try:
                return JSONResponse(work() or {"ok": True})
            except (tr.ExperimentError, Busy) as e:
                return JSONResponse({"error": str(e)}, status_code=400)

        @app.get("/")
        def index():
            return FileResponse(os.path.join(PAGE, "index.html"), headers={"Cache-Control": "no-cache"})

        @app.get("/page/{name}")
        def asset(name: str):
            if name not in ("lab.js", "benchmark.js", "lab.css"):
                raise HTTPException(status_code=404)
            return FileResponse(os.path.join(PAGE, name), headers={"Cache-Control": "no-cache"})

        @app.get("/api/state")
        def state():
            return self.state()

        @app.get("/api/library")
        def library():
            return {"experiments": store.experiments(), "suites": store.suites(), "runs": store.runs(),
                    "suite_runs": store.suite_runs(), "targets": tr.SCENES, "limits": tr.VARY,
                    "prompts": tr.PROMPTS, "max_trials": tr.MAX_TRIALS, "max_ai_trials": tr.MAX_AI_TRIALS,
                    "max_tasks": tr.MAX_TASKS, "faults": sophia.FAULTS, "max_rounds": MAX_ROUNDS,
                    "learnings": store.learnings(), "learn_tasks": ln.TASKS, "benchmarks": store.benchmarks.all(),
                    "harnesses": {k: {"label": h.label, "effort": h.effort} for k, h in HARNESSES.items()}, "benchmark_limits": bm.LIMITS,
                    "jobs": store.jobs(), "learned": store.learned(),
                    "job_tasks": {k: {**ln.TASKS[k], "faults": faults, "prompt": tr.standard_prompt(ln.TASKS[k]["scene"], ln.TASKS[k]["target"])}
                                  for k, faults in co.TASKS.items()},
                    "benches": [{k: b.get(k) for k in ("id", "kind", "started", "status", "fault")} for b in store.benches()]}

        @app.get("/api/bench/{key}")
        def bench(key: str):
            return answer(lambda: store.bench(key))

        @app.get("/api/bench/{key}/{step}")
        def bench_picture(key: str, step: int):
            try:
                return FileResponse(store.bench_picture(key, step))
            except tr.ExperimentError as e:
                raise HTTPException(status_code=404, detail=str(e)) from e

        @app.get("/api/learning/{key}")
        def learning(key: str):
            return answer(lambda: store.learning_result(key))

        @app.get("/api/benchmark/{key}")
        def benchmark(key: str):
            return answer(lambda: store.benchmarks.result(key))

        @app.get("/api/skill-choices")
        def skill_choices():
            return {"skills": store.benchmarks.choices(self.config["skills_dir"])}

        @app.get("/api/benchmarks.csv")
        def benchmarks_csv(ids: str = ""):
            """One line per practice, of these benchmarks (ids separated by commas) or of all."""
            out = io.StringIO()
            writer = csv.DictWriter(out, bm.FIELDS)
            writer.writeheader()
            try:
                writer.writerows(store.benchmarks.table(ids.split(",") if ids else [b["id"] for b in store.benchmarks.all()]))
            except tr.ExperimentError as e:
                raise HTTPException(status_code=404, detail=str(e)) from e
            return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="k1-benchmarks.csv"'})

        @app.get("/api/job/{key}")
        def job(key: str):
            return answer(lambda: store.job_result(key))

        @app.get("/api/failures")
        def failure_log():
            return {"failures": failures(store, skills_hash(self.config["skills_dir"]))}

        @app.get("/api/runs/{key}")
        def run(key: str):
            return answer(lambda: store.run(key))

        @app.get("/api/suite-runs/{key}")
        def suite_run(key: str):
            return answer(lambda: store.suite_run(key))

        @app.get("/api/runs/{key}/steps")
        def steps(key: str, model: str, trial: int):
            return answer(lambda: {"steps": store.steps(key, model, trial)})

        @app.get("/api/runs/{key}/frame")
        def frame(key: str, model: str, trial: int, name: str):
            try:
                return FileResponse(store.frame(key, model, trial, name))
            except tr.ExperimentError as e:
                raise HTTPException(status_code=404, detail=str(e)) from e

        @app.get("/api/live/{number}/{camera}")
        def live(number: int, camera: str):
            workers = lab.workers
            if camera not in CAMERAS or not 0 <= number < len(workers):
                raise HTTPException(status_code=404)
            jpeg = workers[number].sim.image(CAMERAS[camera], max_age=0.3)[1]
            if jpeg is None:
                raise HTTPException(status_code=503)
            return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

        def delete_run(d):
            if lab.busy() and lab.now.get("run") == d.get("id"):
                raise Busy("stop it first")
            about = store.run(d.get("id"))
            if any(about.get(k) for k in PARENTS):
                raise tr.ExperimentError("this run is part of something bigger, such as a suite's run; delete that instead")
            store.delete_run(d.get("id"))

        def delete_suite_run(d):
            if lab.busy() and lab.now.get("suite") == d.get("id"):
                raise Busy("stop it first")
            store.delete_suite_run(d.get("id"))

        def delete_learning(d):
            if lab.busy() and lab.now.get("learning") == d.get("id"):
                raise Busy("stop it first")
            store.delete_learning(d.get("id"))

        def delete_benchmark(d):
            if lab.busy() and lab.now.get("benchmark") == d.get("id"):
                raise Busy("stop it first")
            store.benchmarks.delete(d.get("id"))

        def delete_job(d):
            if lab.busy() and lab.now.get("job") == d.get("id"):
                raise Busy("stop it first")
            store.delete_job(d.get("id"))

        def delete_bench(d):
            if lab.busy() and lab.now.get("bench") == d.get("id"):
                raise Busy("stop it first")
            store.delete_bench(d.get("id"))

        actions = {
            "run-bench": lambda d: {"id": lab.run_bench(d.get("kind"), d.get("seed", 1), d.get("fault") or "", d.get("rounds", 10))},
            "delete-bench": delete_bench,
            "run-learning": self.start_learning,
            "resume-learning": lambda d: lab.resume_learning(d.get("id"), d.get("max_cost_usd")),
            "delete-learning": delete_learning,
            "plan-benchmark": self.plan_benchmark,
            "run-benchmark": self.start_benchmark,
            "resume-benchmark": lambda d: lab.resume_benchmark(d.get("id"), d.get("max_cost_usd")),
            "delete-benchmark": delete_benchmark,
            "run-job": self.start_job,
            "resume-job": lambda d: lab.resume_job(d.get("id"), d.get("max_cost_usd"), d.get("repaired") is True),
            "delete-job": delete_job,
            "forget-skill": lambda d: store.forget(str(d.get("name"))),
            "save": lambda d: {"id": store.save(d.get("experiment"), d.get("id"))},
            "delete": lambda d: store.delete(d.get("id")),
            "delete-run": delete_run,
            "run": self.start,
            "resume": lambda d: lab.resume(d.get("id"), d.get("max_cost_usd")),
            "save-suite": lambda d: {"id": store.save(d.get("experiment"), d.get("id"), suite=True)},
            "delete-suite": lambda d: store.delete(d.get("id"), suite=True),
            "delete-suite-run": delete_suite_run,
            "run-suite": self.start_suite,
            "resume-suite": lambda d: lab.resume_suite(d.get("id"), d.get("max_cost_usd")),
            "stop": lambda d: lab.stop(),
            "replay": lambda d: lab.replay(d.get("id"), d.get("model"), d.get("trial")),
            "look": lambda d: self.look(),
        }

        @app.post("/api/do/{action}")
        async def act(action: str, request: Request):
            if action not in actions:
                raise HTTPException(status_code=404)
            try:
                data = await request.json()
            except ValueError:
                data = None
            if not isinstance(data, dict):
                raise HTTPException(status_code=400, detail="expected a JSON object")
            return await run_in_threadpool(answer, lambda: actions[action](data))

        return app
