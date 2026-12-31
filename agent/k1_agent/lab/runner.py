"""
Runs an experiment: every model gets the same trials, and the simulator, never the model, decides what worked.

The baselines go first, faster than real time. The AI trials follow in rounds, trial 1 by every model, then trial 2...,
so that a run stopped early still compares like with like. Each worker has its own simulator and its own connection to
it, apart from `k1-agent sim`. Rows are saved as they come: a run that was stopped, reached its spending limit or hit
the plan's limit goes on where it was.

A suite is run as one experiment per task, under one spending limit. Its AI trials follow in the same rounds: trial 1 of
every task by every model, then trial 2...
"""
import argparse
import math
import os
import queue
import shutil
import threading
import time

import yaml

from k1_agent import bench, blocks
from k1_agent.client import K1Client, StoppedByOperator
from k1_agent.evals.evaluate import AutoOperator, Page, parse_model, versions
from k1_agent.lab import trials as tr
from k1_agent.lab.benchmark import Benchmark, check as check_benchmark
from k1_agent.lab.coordinator import Job, check as check_job
from k1_agent.lab.learning import Learning, check as check_learning
from k1_agent.lab.store import PARENTS, Store
from k1_agent.pricing import Spending
from k1_agent.primitives import Primitives
from k1_agent.sim import scene as sc
from k1_agent.sim import sophia
from k1_agent.sim.physics import ARM, WRIST, PhysicsSim, build_model, sophia_poses
from k1_agent.skills import SkillLibrary

NOBODY = "Nobody is here to answer: this is an automated test. Decide for yourself with what you can see."


# how much the self-running tests' worlds differ from the ideal one: like the medium level of the shared suites, plus the
# light and the motors
BENCH_VARY = {"board": {"position_mm": 15, "angle_deg": 15, "light": 0.3},
              "blocks": {"position_mm": 20, "angle_deg": 45, "light": 0.3, "motors": 0.1, "friction": 0.2}}
MAX_ROUNDS = 200


class Busy(Exception):
    pass


class Worker:
    """One simulator, the connection an AI drives it through, and what is happening on it."""

    def __init__(self, scene: str):
        self.sim, self.scene = PhysicsSim(scene=scene).start(), scene
        self.now: dict = {}                     # {run, task, model, trial} of the trial under way
        try:
            self.sim.start_pose = self.sim.poses.get("overview")["joints"]
            self.sim.reset(self.sim.start_pose)
            self._wait_for_cameras()
            self.client = K1Client(self.sim.url, self.sim.token).connect()
            self.page = Page(self.sim.url, self.sim.token)      # answers an AI's questions, as a person's page would
            self.page.operator = AutoOperator(NOBODY)
        except BaseException:
            self.sim.stop()
            raise

    def _wait_for_cameras(self):
        deadline = time.monotonic() + 30            # the first picture takes a while, and an AI starts by looking
        while any(self.sim.image(camera)[1] is None for camera in (WRIST, ARM)):
            if time.monotonic() > deadline:
                raise RuntimeError("the simulator's cameras don't start")

    def show(self, scene: str):
        """Make sure the simulator has this scene: a suite's tasks don't all share one."""
        if scene != self.scene:
            self.sim.switch_scene(scene)
            self.scene = scene
            self._wait_for_cameras()

    def close(self):
        for close in (self.page.close, self.client.close, self.sim.stop):
            try:
                close()
            except Exception:
                pass


class Lab:

    def __init__(self, config: dict, store: Store):
        self.config, self.store = config, store
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self.workers: list[Worker] = []
        self.now: dict = {"state": "idle"}      # what the page shows: state, run or suite, or a replay

    # ---- one thing at a time ----

    def busy(self) -> bool:
        return self.now["state"] != "idle"

    def _start(self, now: dict, work):
        with self._lock:
            if self.busy():
                raise Busy("something is already running; stop it or wait for it to finish")
            self._cancel.clear()
            self.now = {"state": "running", **now}

        def body():
            end = {"state": "idle", "last": now.get("run"), "last_suite": now.get("suite"), "last_bench": now.get("bench"),
                   "last_learning": now.get("learning"), "last_benchmark": now.get("benchmark"), "last_job": now.get("job")}
            try:
                end.update(work() or {})
            except Exception as e:
                end["error"] = f"{type(e).__name__}: {e}"[:300]
            finally:
                self.close_workers()
                self.now = end

        self._thread = threading.Thread(target=body, daemon=True)
        self._thread.start()

    def add_worker(self, scene: str):
        self.workers = self.workers + [Worker(scene)]

    def close_workers(self):
        workers, self.workers = self.workers, []
        for worker in workers:
            worker.close()

    def stop(self):
        self._cancel.set()
        if self.busy():
            self.now = {**self.now, "state": "stopping"}
        for worker in list(self.workers):
            worker.sim.controller.stop()
            worker.client.request_stop()

    def wait(self, seconds: float | None = None):
        if self._thread is not None:
            self._thread.join(seconds)

    def state(self) -> dict:
        return {**self.now, "live": [w.now for w in self.workers]}

    # ---- runs ----

    def run(self, spec: dict) -> str:
        if self.busy():
            raise Busy("something is already running; stop it or wait for it to finish")
        spec = tr.check(spec)
        key = self.store.new_run(spec, versions(self.config, self.config["skills_dir"]))
        self._copy_skills(key)
        self._start({"run": key}, lambda: self._run([key], lambda note: self.store.update_run(key, note=note)))
        return key

    def run_suite(self, suite: dict) -> str:
        if self.busy():
            raise Busy("something is already running; stop it or wait for it to finish")
        key = self.store.new_suite_run(suite, versions(self.config, self.config["skills_dir"]))
        for run in self.store.suite_run(key)["runs"]:
            self._copy_skills(run)
        self._start_suite(key)
        return key

    def run_learning(self, spec: dict) -> str:
        if self.busy():
            raise Busy("something is already running; stop it or wait for it to finish")
        key = self.store.new_learning(spec, versions(self.config, self.config["skills_dir"]))
        self._start({"learning": key}, lambda: Learning(self, key).run())
        return key

    def resume_learning(self, key: str, max_cost_usd: float | None = None):
        if self.busy():
            raise Busy("something is already running; stop it or wait for it to finish")
        if max_cost_usd is not None:
            self.store.update_learning(key, spec=check_learning({**self.store.learning(key)["spec"], "max_cost_usd": max_cost_usd}))
        self.store.update_learning(key, note="")
        self._start({"learning": key}, lambda: Learning(self, key).run())

    def run_benchmark(self, spec: dict) -> str:
        if self.busy():
            raise Busy("something is already running; stop it or wait for it to finish")
        key = self.store.benchmarks.new(spec, versions(self.config, self.config["skills_dir"]), self.config["skills_dir"])
        work = Benchmark(self, key)
        self._start({"benchmark": key}, work.run)
        return key

    def resume_benchmark(self, key: str, max_cost_usd: float | None = None):
        if self.busy():
            raise Busy("something is already running; stop it or wait for it to finish")
        Benchmark(self, key)                    # can it go on?
        spec = self.store.benchmarks.about(key)["spec"]
        self.store.benchmarks.update(key, note="", spec=spec if max_cost_usd is None else check_benchmark({**spec, "max_cost_usd": max_cost_usd}))
        self._start({"benchmark": key}, Benchmark(self, key).run)

    def run_job(self, spec: dict) -> str:
        if self.busy():
            raise Busy("something is already running; stop it or wait for it to finish")
        key = self.store.new_job(spec, versions(self.config, self.config["skills_dir"]))
        self._start({"job": key}, lambda: Job(self, key).run())
        return key

    def resume_job(self, key: str, max_cost_usd: float | None = None, repaired: bool = False):
        """Go on with a job that paused. `repaired`: a person has put the bench right: no fault, and the blocks back at their start."""
        if self.busy():
            raise Busy("something is already running; stop it or wait for it to finish")
        about = self.store.job(key)
        spec = about["spec"]
        if about["status"] == "done" or about["status"] == "needs a person" and not (repaired and about["repairable"]):
            raise tr.ExperimentError("this job has ended; start a new one")
        changes = {} if max_cost_usd is None else {"max_cost_usd": max_cost_usd}
        self.store.update_job(key, spec=check_job({**spec, **changes, **({"fault": ""} if repaired else {})}), repairable=False,
                              **({"put_right": len(self.store.rows(about["attempts"]))} if repaired else {}))
        self._start({"job": key}, lambda: Job(self, key).run())

    def _start_suite(self, key: str):
        runs = self.store.suite_run(key)["runs"]
        self._start({"suite": key}, lambda: self._run(runs, lambda note: self.store.update_suite_run(key, note=note)))

    def _copy_skills(self, key: str):
        skills = os.path.join(self.store.run_dir(key), "skills")        # a copy: nothing a trial drafts reaches the next
        if os.path.isdir(self.config["skills_dir"]):
            shutil.copytree(self.config["skills_dir"], skills, ignore=shutil.ignore_patterns("pending"))
        else:
            os.makedirs(skills)

    def resume_suite(self, key: str, max_cost_usd: float | None = None):
        about = self.store.suite_run(key)
        suite = tr.check_suite({**about["suite"], **({} if max_cost_usd is None else {"max_cost_usd": max_cost_usd})})
        if self.busy():
            raise Busy("something is already running; stop it or wait for it to finish")
        for run, spec in zip(about["runs"], tr.suite_experiments(suite)):
            self.store.update_run(run, experiment=spec)
        self.store.update_suite_run(key, suite=suite, note="")
        self._start_suite(key)

    def resume(self, key: str, max_cost_usd: float | None = None):
        about = self.store.run(key)
        if any(about.get(k) for k in PARENTS):
            raise tr.ExperimentError("this run is part of something bigger; continue that instead")
        spec = about["experiment"]
        if max_cost_usd is not None:
            spec = tr.check({**spec, "max_cost_usd": max_cost_usd})
        if self.busy():
            raise Busy("something is already running; stop it or wait for it to finish")
        self.store.update_run(key, experiment=spec, note="")
        self._start({"run": key}, lambda: self._run([key], lambda note: self.store.update_run(key, note=note)))

    def _run(self, keys: list[str], save_note) -> dict:
        """Do what is left of these runs: one, or a suite's, which share their models, trials and limits."""
        runs = {key: self.store.run(key) for key in keys}
        specs, rows = {k: r["experiment"] for k, r in runs.items()}, [row for r in runs.values() for row in r["rows"]]
        done = {(k, row["model"], row["trial"]) for k, r in runs.items() for row in r["rows"] if not row.get("error")}
        first, note = specs[keys[0]], ""
        try:
            for key, spec in specs.items():
                for who in [m for m in spec["models"] if m in tr.BASELINES]:
                    tr.run_practice(spec, who, lambda row, who=who, key=key: self.store.add_row(key, {"model": who, **row}),
                                    self._cancel.is_set, {t for k, m, t in done if (k, m) == (key, who)})
            ai, jobs = [m for m in first["models"] if m not in tr.BASELINES], []
            for trial in range(first["trials"] if ai else 0):
                for number, key in enumerate(keys):
                    turn = (trial + number) % len(ai)               # nobody always goes first
                    jobs += [(key, m, trial) for m in ai[turn:] + ai[:turn] if (key, m, trial) not in done]
            if jobs and not self._cancel.is_set():
                note = self._run_ai(specs, jobs, rows)
            if self._cancel.is_set():
                note = "stopped"
        except Exception as e:
            note = f"broke off: {type(e).__name__}: {e}"[:300]
            raise
        finally:
            save_note(note)
        return {}

    def _run_ai(self, specs: dict[str, dict], jobs: list[tuple], rows: list[dict]) -> str:
        limits = specs[jobs[0][0]]
        spending = Spending(limits["max_cost_usd"])
        for row in rows:
            if row["model"] not in tr.BASELINES:
                spending.count_cost(row)
        pending: queue.Queue = queue.Queue()
        for job in jobs:
            pending.put(job)
        lock, broken, notes = threading.Lock(), {}, []
        cap, under_way = limits.get("max_trial_usd"), 0         # with a cap, a trial only starts if it can't pass the limit

        def work(worker: Worker):
            nonlocal under_way
            while not self._cancel.is_set():
                try:
                    key, model, trial = pending.get_nowait()
                except queue.Empty:
                    return
                with lock:
                    if spending.over_budget() or cap and spending.spent + spending.estimated() + (under_way + 1) * cap > limits["max_cost_usd"]:
                        notes[:] = [f"paused at the spending limit of ${limits['max_cost_usd']:g}"]
                        return
                    if model in broken:         # signed out, over the plan's limit...: more trials would fail the same
                        continue
                    under_way += 1
                worker.show(specs[key]["scene"])
                row = self._trial(worker, key, specs[key], model, trial)
                self.store.add_row(key, row)
                with lock:
                    under_way -= 1
                    spending.count_cost(row)
                    if row.get("error") and not self._cancel.is_set():
                        broken[model] = row["error"]

        def guarded(worker: Worker):
            try:
                work(worker)
            except Exception as e:
                notes.append(f"broke off: {type(e).__name__}: {e}"[:300])

        for key, _, _ in jobs[:limits["at_once"]]:
            if not self._cancel.is_set():
                self.add_worker(specs[key]["scene"])
        threads = [threading.Thread(target=guarded, args=(w,), daemon=True) for w in self.workers]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return "; ".join(notes + [f"{m}: {e}" for m, e in broken.items()])[:600]

    def _trial(self, worker: Worker, key: str, spec: dict, model: str, trial: int, change: dict | None = None) -> dict:
        """One try by an AI, on layout `trial` or in the world that `change` describes."""
        from k1_agent.cli import build_task_runner

        sim, client, change = worker.sim, worker.client, tr.sample(spec, trial) if change is None else change
        row = {"model": model, "trial": trial, "change": change, "ok": False, "outcome": "broke off", "claimed": False,
               "said": "", "wall_s": 0.0, "cost_usd": None}
        folder = self.store.trial_dir(key, model, trial)
        shutil.rmtree(folder, ignore_errors=True)               # an attempt that broke off
        os.makedirs(folder)
        worker.now = {"run": key, "task": spec["name"], "model": model, "trial": trial}
        # the trial's own settings, for this process and for the MCP server a coding agent starts
        config = {k: v for k, v in self.config.items() if k != "config_path"}
        config.update(runs_dir=folder, skills_dir=os.path.join(self.store.run_dir(key), "skills"), **tr.room(spec, config))
        if spec.get("max_trial_usd"):
            for agent in ("claude_code", "antigravity"):
                config[agent] = {**(config.get(agent) or {}), "max_budget_usd": spec["max_trial_usd"]}
        path = os.path.join(folder, "config.yaml")
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(config, f)
        config["config_path"] = path
        args = argparse.Namespace(url=sim.url, provider=None, model=None, profile="teach", allow_motion=True,
                                  allow_enable=False, max_steps=None, attempts=None)
        began = time.monotonic()
        try:
            sim.poses.forget_saved()            # poses that an AI saved in an earlier trial
            sim.reset(sim.start_pose, change=change)
            sim.controller.set_gripper(1.0)
            client.clear_stopped()
            if self._cancel.is_set():
                return {**row, "error": "stopped"}
            client.wait_for(lambda s: s.get("ready"), timeout=3.0, after_seq=client.state_seq)
            run_task, _ = build_task_runner(config, args, client, log=lambda text: None, spec=parse_model(model))
            began = time.monotonic()
            result = run_task(spec["prompt"], "tools", worker.page.operator)
        except Exception as e:                  # no sign-in, a bad key, the network: says nothing about the model
            stopped = self._cancel.is_set()
            return {**row, "wall_s": round(time.monotonic() - began, 1),
                    "error": "stopped" if stopped else f"{type(e).__name__}: {e}"[:300]}
        finally:
            worker.now = {}
        with sim._lock:
            verdict = tr.judge(sim.world, spec)
        row.update(verdict, claimed=result.success, said=(result.summary or "")[:600], reason=result.reason,
                   wall_s=round(time.monotonic() - began, 1), cost_usd=result.cost_usd, calls=result.llm_calls,
                   program_said=self.store.program_said(key, model, trial))
        if result.reason in ("error", "stopped"):
            row.update(ok=False, error="stopped" if result.reason == "stopped" else (result.summary or "error")[:300])
        return row

    # ---- the self-running tests: no AI, and the simulator's truth is only written down beside the verdict ----

    def run_bench(self, kind: str, seed: int = 1, fault: str = "", rounds: int = 10) -> str:
        """Test the Sophia Lake ("board"), or practise with a block ("blocks"). See k1_agent.bench and k1_agent.blocks."""
        if self.busy():
            raise Busy("something is already running; stop it or wait for it to finish")
        whole = all(isinstance(v, int) and not isinstance(v, bool) for v in (seed, rounds))
        if kind not in BENCH_VARY or not whole or not 0 <= seed <= 1_000_000 or not 1 <= rounds <= MAX_ROUNDS:
            raise tr.ExperimentError(f"a test is one of {', '.join(BENCH_VARY)}, with a seed and 1 to {MAX_ROUNDS} rounds")
        if fault and (kind != "board" or fault not in sophia.FAULTS):
            raise tr.ExperimentError(f"a board's fault is one of {', '.join(sophia.FAULTS)}")
        about = {"kind": kind, "seed": seed, "versions": versions(self.config, self.config["skills_dir"]),
                 **({"fault": fault} if kind == "board" else {"wanted": rounds})}
        key = self.store.new_bench(about)
        self._start({"bench": key}, lambda: self._bench(key, kind, seed, fault, rounds))
        return key

    def _bench(self, key: str, kind: str, seed: int, fault: str, rounds: int):
        scene, report = {"board": "sophia", "blocks": "tabletop"}[kind], self.store.bench(key)
        worker = None
        try:
            worker = Worker(scene)
            worker.now = {"bench": kind}
            self.workers = [worker]
            sim, client = worker.sim, worker.client
            if kind == "board":                 # poses over every button, not only those an AI gets
                objects = sc.Scene.from_spec(scene).objects
                poses = sophia_poses(build_model(objects), objects[0], tuple(sophia.BUTTONS))
                sim.poses.replace({name: {"gripper": None, **pose} for name, pose in poses.items()})
            change = tr.sample({"seed": seed, "vary": BENCH_VARY[kind]}, 0)
            sim.reset(sim.start_pose, change={**change, "faults": [fault] if fault else []})
            client.wait_for(lambda s: s.get("ready"), timeout=3.0, after_seq=client.state_seq)
            prims = Primitives(client, allow_motion=True, max_steps=1_000_000)
            presses = dict(sim.board.presses) if kind == "board" else {}

            def on_row(row: dict):
                nonlocal presses
                if kind == "board":
                    now = dict(sim.board.presses)
                    truth = [b for b in now if now[b] > presses[b]]
                    presses = now
                    row = {**row, "really": "pressed " + ", ".join(truth) if truth else "nothing pressed"}
                else:
                    x, y, z = sim.position("red_block")
                    row = {**row, "really": "in the gripper" if z > tr.LIFTED else "on the table" + (
                        f", {1000 * math.dist(row['spot'], (x, y)):.0f} mm from the spot" if row.get("spot") else "")}
                if row["result"] != bench.WORKED and prims.last_frame:
                    self.store.bench_picture(key, len(report["steps"]), prims.last_frame)
                    row["picture"] = True
                report["steps"].append(row)
                self.store.save_bench(key, report)

            if kind == "board":
                test = bench.BoardTest(bench.skill_presser(prims, SkillLibrary(self.config["skills_dir"])), sim.read_serial, on_row=on_row)
                end = test.run()
                end.pop("presses")
            else:
                end = blocks.BlockPractice(prims, seed=seed, on_row=on_row, cancelled=self._cancel.is_set).run(rounds)
                end.pop("steps")
            report.update(end)
        except StoppedByOperator:
            report["status"] = "stopped"
        except Exception as e:
            report.update(status="stopped" if self._cancel.is_set() else "broke off", findings=[f"{type(e).__name__}: {e}"[:300]])
            if not self._cancel.is_set():
                raise
        finally:
            self.store.save_bench(key, report)

    # ---- watching a baseline's trial again ----

    def replay(self, key: str, who: str, trial: int):
        spec = self.store.run(key)["experiment"]
        if who not in tr.BASELINES or who not in spec["models"] or not isinstance(trial, int) or \
                not 0 <= trial < spec["trials"]:
            raise tr.ExperimentError("only the trials of saved poses and perfect sight can be replayed")

        def work():
            worker = Worker(spec["scene"])
            worker.now = {"model": who, "trial": trial}
            self.workers = [worker]
            worker.sim.reset(worker.sim.start_pose, change=tr.sample(spec, trial))
            with worker.sim._lock:
                script = tr.make_script(worker.sim.world, spec, who)
            finished = not self._cancel.is_set() and worker.sim.play(script)
            with worker.sim._lock:
                outcome = tr.judge(worker.sim.world, spec)["outcome"] if finished else "stopped"
            time.sleep(0 if self._cancel.is_set() else 1.5)     # so that its end can be seen
            return {"replayed": outcome}

        self._start({"run": key, "replay": True}, work)
