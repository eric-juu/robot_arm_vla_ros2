"""
Practice for an AI that is to learn a task: it may start again on a new layout as often as it likes, and ask what really
happened. Only a learning session gets this (k1_agent.lab.learning), never a trial that counts.

The Lab owns the simulator, and a coding agent's tools run in another process. So the Lab opens a small desk on this
computer (PracticeDesk) and the tools ask it (Practice), with a password that only the learning session's config has.
"""
import json
import secrets
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from k1_agent.lab import trials as tr


class PracticeDesk:
    """Practice layouts of `spec` on `sim`: the seed's first, second, ... `log` keeps what came of each one."""

    def __init__(self, sim, spec: dict, minutes: float):
        self.sim, self.spec, self.ends = sim, spec, time.monotonic() + 60 * minutes
        self.token, self.log, self._lock = secrets.token_hex(16), [], threading.Lock()
        desk = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                work = {"/new": desk.new, "/check": desk.check}.get(self.path)
                if work is None or not secrets.compare_digest(self.headers.get("X-Token", ""), desk.token):
                    self.send_error(403)
                    return
                body = json.dumps(work()).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    @property
    def access(self) -> dict:
        return {"url": f"http://127.0.0.1:{self._server.server_port}", "token": self.token}

    def _left(self) -> dict:
        return {"layout": len(self.log), "minutes_left": round(max(0.0, self.ends - time.monotonic()) / 60, 1)}

    def new(self) -> dict:
        with self._lock:
            self._look()
            if time.monotonic() > self.ends:
                return {"ok": False, "error": "time_is_up", "message": "practice is over: save your skill and call done", **self._left()}
            self.sim.poses.forget_saved()
            self.sim.reset(self.sim.start_pose, change=tr.sample(self.spec, len(self.log)))
            self.sim.controller.set_gripper(1.0)
            self.log.append({"ok": False, "outcome": "not tried"})
            time.sleep(0.5)                     # a picture and a joint state of the new layout
            return {"ok": True, **self._left()}

    def _look(self) -> dict:
        if self.log:
            with self.sim._lock:
                verdict = tr.judge(self.sim.world, self.spec)
            self.log[-1] = {k: verdict[k] for k in ("ok", "outcome")}
        return self.log[-1] if self.log else {"ok": False, "outcome": "not tried"}

    def check(self) -> dict:
        with self._lock:
            found = self._look()
            return {"ok": True, "task_done": found["ok"], "what_happened": found["outcome"], **self._left()}

    def close(self):
        self._server.shutdown()
        self._server.server_close()


class Practice:
    """The tools' side of the desk."""

    def __init__(self, url: str, token: str, record: bool = False):
        self.url, self.token, self.record = url, token, record       # record: the AI may look up every step of its tries

    def _ask(self, what: str) -> dict:
        request = urllib.request.Request(f"{self.url}/{what}", b"{}", {"X-Token": self.token})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except (urllib.error.URLError, OSError, ValueError) as e:
            return {"ok": False, "error": "unavailable", "message": f"practice isn't available: {e}"}

    def new(self) -> dict:
        return self._ask("new")

    def check(self) -> dict:
        return self._ask("check")
