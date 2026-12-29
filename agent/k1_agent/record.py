"""
Recordings for the public page (showcase/): a skill's program does its task once in the simulator, without an AI, and
every position is written down, so that the page can play it back in 3D.

    python -m k1_agent.record skills/press-moved-button.py OUT.json --start above_rst --x 18 --y -14 --turn 12

It is one new run, in real time, and the file keeps its own verdict, whatever that is. x (away from the arm), y (to its left)
and turn say where the board or the block is, from its usual place.
"""
import argparse
import json
import math
import threading
import time

from k1_agent.lab import trials as tr

FPS, SCALE = 20, 10_000


class Recorder:
    """Writes down the whole world FPS times a second of its own time, and what changes on the board."""

    def __init__(self, sim):
        self.sim, self.frames, self.events, self.lights = sim, [], [], []
        self.now, self._began, self._logged, self._stop = 0.0, None, 0, threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join()

    def note(self, text: str):
        self.events.append([round(self.now, 2), text])

    def _run(self):
        while not self._stop.is_set():
            with self.sim._lock:
                world, t = self.sim.world, float(self.sim.world.data.time)
                self._began = t if self._began is None else self._began
                self.now = t - self._began
                if self.now >= len(self.frames) / FPS:
                    self.frames.append([round(float(v) * SCALE) for v in world.data.qpos])
                    if world.board is not None:
                        self._look(world.board)
            time.sleep(0.005)

    def _look(self, board):
        lit = sorted(f"{led} {color}" for led, color in board.lit)
        if not self.lights or self.lights[-1][1] != lit:
            self.lights.append([round(self.now, 2), lit])
        for t, text in board.log[self._logged:]:
            self.events.append([round(t - self._began, 2), text])
        self._logged = len(board.log)


def packed(frames: list) -> list:
    """Every number as its change since the frame before: small numbers, which compress well."""
    return [frames[0]] + [[b - a for a, b in zip(one, two)] for one, two in zip(frames, frames[1:])]


def record(code: str, scene: str, target: str, change: dict, start: str | None = None) -> dict:
    """`start`: a saved pose to go to before the program, if it needs one."""
    from k1_agent.cli import load_config
    from k1_agent.lab.runner import Worker
    from k1_agent.primitives import Primitives
    from k1_agent.sandbox import jsonable
    from k1_agent.tools import ArmToolbox

    config, worker = load_config(None), Worker(scene)
    try:
        sim, client = worker.sim, worker.client
        sim.reset(sim.start_pose, change=change)
        client.wait_for(lambda s: s.get("ready"), timeout=3.0, after_seq=client.state_seq)
        time.sleep(0.5)                                 # a picture of the new layout
        prims = Primitives(client, allow_motion=True, max_steps=config["max_steps"], max_step_rad=config["max_step_rad"],
                           tolerance=config["tolerance"], move_timeout=config["move_timeout"])
        with Recorder(sim) as recorder:
            said = prims.note
            prims.note = lambda text, *a, **k: (recorder.note(text), said(text, *a, **k))[1]
            if start and not prims.go_pose(start)["ok"]:
                raise RuntimeError(f"the arm could not reach {start}")
            result = ArmToolbox(prims, None, program_timeout=config["program_timeout"]).run_program(code)
            time.sleep(0.5)
        with sim._lock:
            verdict = tr.judge(sim.world, {"scene": scene, "target": target})
    finally:
        worker.close()
    return {"scene": scene, "target": target, "change": change, "ok": verdict["ok"], "outcome": verdict["outcome"],
            "returned": jsonable(result.returned), "error": result.error, "fps": FPS, "scale": SCALE,
            "events": sorted(recorder.events, key=lambda e: e[0]), "lights": recorder.lights, "frames": packed(recorder.frames)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("program")
    parser.add_argument("out")
    parser.add_argument("--scene", default="sophia", choices=list(tr.SCENES))
    parser.add_argument("--target", default="rst")
    parser.add_argument("--start", help="a saved pose to go to first")
    parser.add_argument("--x", type=float, default=0, help="mm")
    parser.add_argument("--y", type=float, default=0, help="mm")
    parser.add_argument("--turn", type=float, default=0, help="degrees")
    args = parser.parse_args()
    with open(args.program, encoding="utf-8") as f:
        code = f.read()
    change = {"x": args.x / 1000, "y": args.y / 1000, "yaw": math.radians(args.turn)}
    made = record(code, args.scene, args.target, change, args.start)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(made, f, separators=(",", ":"))
    print(f"{args.out}: {made['outcome']}, {len(made['frames']) / FPS:.0f} s; program returned {made['returned']}; error {made['error']}")
    for t, text in made["events"]:
        print(f"  {t:6.1f} s  {text}")


if __name__ == "__main__":
    main()
