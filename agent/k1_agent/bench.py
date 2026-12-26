"""
The Sophia Lake tests itself, with nobody watching and no AI: the arm presses every button, and what the board prints
on its two serial ports decides whether that worked (BoardTest).

A press gets one of three answers, and "can't tell" never counts as success:

    worked        the board reported exactly this press
    failed        the board was running and reporting before and after, but didn't notice this press, or noticed another
    can't tell    the port was silent, the chip restarted by itself, or the log and the lights disagree

The lights are a second witness: if the port is silent, a change of the lights shows that the press worked; no change
proves nothing then. What the test needs is passed in, so that it runs the same on a simulated and a real board:

    press(button) -> {"pushed": bool, "lights": "confirmed" | "missed" | "can't tell", "reason": str}
    read(port, after) -> [(number, time, text)]     the port's lines after line number `after`

The messages are the ones of k1_agent.sim.sophia; the real board's software has to print something like them.
"""
import re
import time

WORKED, FAILED, UNKNOWN, SKIPPED = "worked", "failed", "can't tell", "not tested"
# button -> the port that reports it. The resets come first: they start the chip and the FPGA, which report the others
PORTS = {"rst": "soc", "sw1": "soc", "sw2": "soc", "sw3": "soc", "sw4": "soc", "fpga_rst": "fpga", "sw8": "fpga", "sw9": "fpga"}
RESETS = {"soc": "rst", "fpga": "fpga_rst"}
OWNER = {"soc": "chip", "fpga": "FPGA"}
STARTED = {"soc": re.compile(r"^boot\b"), "fpga": re.compile(r"^ready\b")}
PRESSED, ALIVE = re.compile(r"^button (\w+) pressed"), re.compile(r"^alive\b")
WATCH = 2.5                     # s of listening before and after a press: at least two "alive" lines, and a whole restart
TRIES = 2                       # presses of one button that the board didn't notice, before it counts as failed
MAX_RECOVERIES = 2              # times RST may bring back a chip that stopped responding


class Log:
    """What the board printed, each line once: new() returns {port: [text]} since the last call."""

    def __init__(self, read):
        self._read, self._last = read, dict.fromkeys(RESETS, 0)

    def new(self) -> dict[str, list[str]]:
        found = {}
        for port in self._last:
            lines = self._read(port, self._last[port])
            if lines:
                self._last[port] = lines[-1][0]
            found[port] = [text for _, _, text in lines]
        return found


def heard(lines: dict[str, list[str]]) -> dict[str, int]:
    """How often the board reported each button; a start of the chip or the FPGA counts as its reset button."""
    found: dict[str, int] = {}
    for port, texts in lines.items():
        for text in texts:
            match = PRESSED.match(text)
            name = match.group(1) if match else RESETS[port] if STARTED[port].match(text) else None
            if name:
                found[name] = found.get(name, 0) + 1
    return found


def alive(lines: list[str]) -> bool:
    return any(ALIVE.match(text) for text in lines)


def judge_log(button: str, before: dict, during: dict, after: dict) -> dict:
    """Did the board notice this press? The arguments are what it printed while nothing had moved yet, during the
    press, and in the last seconds, when the arm was already back: {port: [text]}."""
    port = PORTS[button]
    owner, reset = OWNER[port], button in RESETS.values()
    found = heard({p: during[p] + after[p] for p in during})
    others = sorted(set(found) - {button})
    silent = not alive(after[port]) and not found.get(button)

    def answer(result, why):
        return {"result": result, "why": why, "silent": silent}
    restarted = [OWNER[p] for p, name in RESETS.items() if name in others]
    if restarted:
        return answer(UNKNOWN, f"the {' and the '.join(restarted)} restarted, which this button doesn't do")
    if others:
        return answer(FAILED, f"the board reported {', '.join(others)} {'as well' if button in found else 'instead'}")
    if button in found:
        if reset and (found[button] > 1 or button in heard(before)):
            return answer(UNKNOWN, f"the {owner} keeps restarting, so this start proves nothing")
        times = "" if found[button] == 1 else f", {found[button]} times"
        return answer(WORKED, f"the {owner} {'started again' if reset else 'reported it'}{times}")
    if silent:
        return answer(UNKNOWN, f"the {owner}'s log " + ("went silent" if alive(before[port]) else "is silent"))
    if not alive(before[port]):
        return answer(UNKNOWN, f"the {owner}'s log only came on during the press")
    return answer(FAILED, f"the {owner} was running and reported nothing")


def with_lights(answer: dict, lights: str | None) -> dict:
    """The log's answer, checked against the lights: "confirmed", "missed" or "can't tell"."""
    if answer["result"] == UNKNOWN and answer["silent"] and lights == "confirmed":
        return {**answer, "result": WORKED, "why": answer["why"] + ", but the lights changed", "by": "lights"}
    if (answer["result"], lights) in ((WORKED, "missed"), (FAILED, "confirmed")):
        return {**answer, "result": UNKNOWN, "why": f"the log and the lights disagree ({answer['why']})"}
    return {**answer, "by": "log"}


class BoardTest:
    """Presses every button once and says whether the board passed, failed, or needs a person. It presses again only
    if the board clearly didn't notice, and presses RST to bring back a chip that stopped responding."""

    def __init__(self, press, read, buttons=tuple(PORTS), sleep=time.sleep, on_row=lambda row: None):
        unknown = [b for b in buttons if b not in PORTS]
        if unknown or not buttons:
            raise ValueError(f"buttons must be some of {', '.join(PORTS)}")
        self._press, self._sleep, self._on_row = press, sleep, on_row
        self.log = Log(read)
        self.buttons = [b for b in PORTS if b in buttons]
        self.rows: list[dict] = []              # every press, in order
        self.findings: list[str] = []           # what was wrong with the board besides single buttons
        self._lost: dict[str, str] = {}         # port -> why its buttons can't be tested
        self._recoveries = 0
        self._stuck = ""                        # why the arm can't go on

    def check(self, button: str) -> dict:
        """Press it and judge that."""
        self.log.new()
        self._sleep(WATCH)
        before = self.log.new()
        pressed = self._press(button)
        during = self.log.new()
        if not pressed["pushed"]:
            self._stuck = pressed.get("reason") or "the arm could not press"
            row = {"result": UNKNOWN, "why": f"not pressed: {self._stuck}", "silent": False}
        else:
            self._sleep(WATCH)
            after = self.log.new()
            for lines in (before, during, after):       # a chip known to be ill says nothing about the FPGA's buttons
                for ill in self._lost:
                    lines[ill] = []
            row = with_lights(judge_log(button, before, during, after), pressed.get("lights"))
            port = PORTS[button]
            row["log"] = [t for t in during[port] + after[port] if not ALIVE.match(t)][-6:]
        row = {"button": button, "lights": pressed.get("lights"), **row, **({"seen": pressed["seen"]} if pressed.get("seen") else {})}
        self.rows.append(row)
        self._on_row(row)
        return row

    def _recover(self) -> bool:
        """Bring a silent chip back with RST."""
        if self._recoveries >= MAX_RECOVERIES:
            return False
        self._recoveries += 1
        return self.check("rst")["result"] == WORKED

    def _test(self, button: str) -> dict:
        port, tries, recovered = PORTS[button], 0, False
        while True:
            row, tries = self.check(button), tries + 1
            if row["result"] == WORKED or self._stuck:
                return row
            if button in RESETS.values() or row["result"] == FAILED:
                if tries < TRIES:                               # harmless: nothing happened, or it only resets again
                    continue
                if row["result"] == UNKNOWN and not (button in RESETS.values() and OWNER[port] not in row["why"]):
                    self._lost[port] = row["why"]
                return row
            if row["silent"] and not recovered and port == "soc":
                if self._recover():
                    self.findings.append(f"the chip stopped responding around {button}; RST brought it back")
                    recovered, tries = True, 0
                    continue
                if not self._stuck:
                    self._lost[port] = "the chip stopped responding and RST didn't bring it back"
            elif row["silent"] or "restart" in row["why"]:
                self._lost[port] = row["why"]
            return row

    def run(self) -> dict:
        began, results = time.monotonic(), []
        for button in self.buttons:
            why = self._stuck or self._lost.get(PORTS[button])
            row = {"result": SKIPPED, "why": why} if why else self._test(button)
            results.append({"button": button, "presses": sum(r["button"] == button for r in self.rows),
                            **{k: row[k] for k in ("result", "why", "by") if k in row}})
        return {**self._conclude(results), "seconds": round(time.monotonic() - began, 1), "buttons": results,
                "presses": self.rows}

    def _conclude(self, results: list[dict]) -> dict:
        named = {kind: [r["button"] for r in results if r["result"] == kind] for kind in (WORKED, FAILED, UNKNOWN, SKIPPED)}
        findings = list(self.findings)
        for button in named[FAILED]:
            others = [r for r in results if r["button"] != button]
            first_time = [r for r in others if r["result"] == WORKED and r["presses"] == 1]
            missed = [r["button"] for r in others if r["result"] == FAILED or r["result"] == WORKED and r["presses"] > 1]
            findings.append(f"{button} failed {TRIES} times. " + (
                f"The arm missed {', '.join(missed)} too, so suspect its aim before the button" if missed else
                f"{len(first_time)} others worked at the first press, so suspect the button" if len(first_time) > 1 else
                "It could be the button or the arm's aim: too few others worked to say"))
        by_lights = [r["button"] for r in results if r.get("by") == "lights"]
        if by_lights:
            findings.append(f"The board reacts ({', '.join(by_lights)}: the lights changed) but its log doesn't arrive: check the USB cables")
        elif len(self._lost) == len(RESETS) and all("silent" in why for why in self._lost.values()):
            findings.append("Neither log says anything: check the power and the USB cables")
        findings += [f"The {OWNER[port]}: {why}" for port, why in self._lost.items() if not by_lights]
        if self._stuck:
            findings.append(f"The arm stopped: {self._stuck}")
        if named[UNKNOWN] or named[SKIPPED] or by_lights:
            status = "needs a person"
        else:
            status = "failed" if findings else "passed"
        return {"status": status, "findings": findings}


def skill_presser(prims, skills, name: str = "press-moved-button"):
    """press(button) for BoardTest with the approved skill: it finds the board with the camera, wherever it is now."""
    from k1_agent.tools import ArmToolbox

    code = skills.read_code(name)
    if code is None:
        raise ValueError(f"the board test needs the approved skill {name}")
    toolbox = ArmToolbox(prims, skills)

    def press(button: str) -> dict:
        reached = prims.go_pose(f"above_{button}")
        if not reached["ok"]:
            return {"pushed": False, "reason": reached.get("message", "could not reach the button")}
        result = toolbox.run_program(code)
        said = result.returned if isinstance(result.returned, dict) else {}
        return {"pushed": bool(said.get("pushed")), "lights": said.get("press"),
                "reason": result.error or said.get("reason") or "", "seen": {k: said[k] for k in ("moved_x_mm", "moved_y_mm", "turned_deg", "aim_error_mm") if k in said}}
    return press
