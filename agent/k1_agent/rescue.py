"""
The frozen-chip demo without an AI: a watchdog reads the chip's console, and when the chip goes quiet the arm presses RST
and the program is loaded again (`k1-agent sim frozen-chip --rescue`). An AI can do the same job with the same
primitives: read_console, reload_program and the taught poses over RST.

The board has to be in its usual place, because the poses are taught. What counts as rescued: after loading, the chip
says that it started and then counts on. That the arm made its moves proves nothing.
"""
import re
import time

from k1_agent.client import StoppedByOperator
from k1_agent.primitives import Primitives

ALIVE, STARTED = re.compile(r"^alive\b"), re.compile(r"^boot\b")
QUIET = 4.0                     # s without a line from the chip, which prints one every second, before it counts as frozen
CHECK = 5.0                     # s after loading in which it must start and print two "alive" lines
TRIES = 2                       # presses of RST before a person has to look
PRESS = ("above_rst", "near_rst", "press_rst", "near_rst", None, "above_rst")        # None: LIFT
LIFT = ("shoulder_lift", 0.05)  # rad. Straight from "near" to "above" the tip drifts and brushes the USB socket beside RST


class Console:
    """The chip's lines, each once. The console gives the latest lines without numbers, so the time tells them apart."""

    def __init__(self, prims: Primitives):
        self._prims, self._seen = prims, []

    def new(self) -> list[str] | None:
        """What the chip printed since the last call, or None if the console can't be read."""
        answer = self._prims.read_console(200)
        if not answer["ok"]:
            return None
        lines = [(line["time"], line["text"]) for line in answer["lines"] if line["port"] == "soc"]
        fresh = [line for line in lines if line not in self._seen]
        self._seen = lines
        return [text for _, text in fresh]


def rescue(prims: Primitives, console: Console, log, sleep=time.sleep) -> bool:
    """Bring a silent chip back. Returns whether its console shows that it runs again."""
    def say(text):
        prims.note(text)
        log(text)

    say("The chip went quiet. Trying the debugger first")
    loaded = prims.reload_program()
    if not loaded["ok"]:
        say(f"That failed: {loaded['message']}")
    for attempt in range(1, TRIES + 1):
        if not loaded["ok"]:
            say("Pressing RST")
            for pose in PRESS:
                moved = prims.go_pose(pose) if pose else prims.move_joint_delta(*LIFT)
                sleep(0.4)                      # the arm settles, and the button is really held
                if not moved["ok"]:
                    say(f"The arm could not {'go to ' + pose if pose else 'lift off'}: {moved.get('message', moved['error'])}. A person has to look")
                    return False
            console.new()
            say("Loading the program again")
            loaded = prims.reload_program()
            if not loaded["ok"]:
                say(f"That failed: {loaded['message']}")
                continue
        heard, until = [], time.monotonic() + CHECK
        while time.monotonic() < until:
            heard += console.new() or []
            if any(STARTED.match(t) for t in heard) and sum(bool(ALIVE.match(t)) for t in heard) >= 2:
                say("The chip is counting again: rescued")
                return True
            sleep(0.25)
        say(f"Loaded, but the chip doesn't count (attempt {attempt} of {TRIES})")
        loaded = {"ok": False}
    say("The chip did not come back. A person has to look")
    return False


def watch(prims: Primitives, log=print, sleep=time.sleep, rescues: int | None = None) -> list[bool]:
    """Watch the chip and rescue it each time it freezes, until STOP is pressed or after `rescues` times. A chip that
    could not be rescued is left alone until it prints something again."""
    console, results, counting, last = Console(prims), [], False, time.monotonic()
    log("Watching the chip's console")
    while rescues is None or len(results) < rescues:
        prims.client.check_stopped()            # reading the console alone wouldn't notice STOP
        lines = console.new()
        if lines is None:                       # another scene, without a chip
            counting = False
        elif lines:
            counting, last = any(ALIVE.match(t) for t in lines) or counting, time.monotonic()
        elif counting and time.monotonic() - last > QUIET:
            prims.steps_used = 0                # each rescue has its own budget of moves
            results.append(rescue(prims, console, log, sleep))
            counting, last = results[-1], time.monotonic()
        sleep(0.5)
    return results


class StartedOver(Exception):
    """The scene was reset while the watchdog was at work."""


def attend(sim, prims: Primitives, log=print):
    """Watch the chip in `sim` in every run of the experiment (the Start button on the page). Never returns."""
    while True:
        while (sim.experiment() or {"phase": "ready"})["phase"] == "ready":
            time.sleep(0.1)
        run = sim.resets

        def sleep(seconds):
            time.sleep(seconds)
            if sim.resets != run:
                raise StartedOver

        prims.client.clear_stopped()            # a STOP from an earlier run
        log("Started: the chip counts, and will freeze")
        try:
            if watch(prims, log, sleep, rescues=1) == [False]:
                sim.give_up("the watchdog could not bring the chip back")
            log("The experiment is over. The button on the page runs it again")
        except StoppedByOperator:
            sim.give_up("STOP was pressed")
            log("STOP was pressed: the experiment is over. The button on the page runs it again")
        except StartedOver:
            log("The scene was reset")
        while sim.resets == run:
            time.sleep(0.1)
