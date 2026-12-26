# Tests that run by themselves

Two tests need no AI, no money and nobody watching. The arm does something, **checks its own work without asking the simulator**, and goes on.

| Test | What it does |
|---|---|
| **Sophia Lake** | Presses all 8 buttons and reads the board's log. About 5 minutes |
| **Block practice** | Picks up the red block, checks that it holds it, puts it down somewhere new, checks that, and starts again. About 20 seconds a round |

So far they only run in the simulator.

## Running one

In the Lab (`k1-agent lab`): press **New test**. Or in the terminal, in the `agent` folder:

```bash
k1-agent bench board                        # a healthy board
k1-agent bench board --fault broken_sw3     # does the test notice a broken button?
k1-agent bench blocks --rounds 10
k1-agent bench failures                     # what keeps failing
```

The result is **passed**, **failed** (something is wrong with the board), **finished with failures** (blocks) or **needs a person** (it couldn't find out, and says why).

## How it knows whether something worked

Every step gets one of three answers. **"Can't tell" never counts as success.**

**The board** is judged by its serial log. Each of its two USB sockets carries one: the chip's and the FPGA's.

| Answer | When |
|---|---|
| Worked | The board reported exactly this press |
| Failed | The board was running and reporting, and didn't notice the press, or noticed another button |
| Can't tell | The log is silent, the chip restarted by itself, or the log and the lights disagree |

It presses again only if the board clearly didn't notice. If the chip stops responding, it presses RST, tries again and reports it.

**A block** has no log, so two witnesses must agree:

- **The fingers** stop early on a block and close fully on nothing.
- **The camera** sees a held block stay at the same place in the picture while the arm moves.

The Lab writes what really happened in the simulator beside each answer. The test never sees that; it's there to check the check.

## What keeps failing

**What keeps failing** in the Lab goes through all saved runs and tests and says what to do about each failure:

| Advice | When |
|---|---|
| Comes back: find the cause, then fix or write a skill | 3 times or more, and still there in the latest run |
| Perfect sight fails too | The setup, the motion or the simulator is the problem, not the skill |
| Watch it | Fewer than 3 times |
| Looks solved | The latest run has at least 3 attempts without it |

To leave out a run that turned out to be wrong, start the `note` in its `run.json` (or its suite's file) with `INVALID`.

## Before the real board and arm

1. **The board's software has to print something like this.** Our messages are made up; the wiring is from the C1 schematics:

   ```
   boot: chip started            the chip, after RST. The FPGA prints: ready
   button sw1 pressed (3)        sw1 to sw4 from the chip, sw8 and sw9 from the FPGA
   alive 12                      every second. Without it, silence can't be told from a missed press
   ```
2. **Somebody has to write the part that reads the USB port.** `BoardTest` takes any `read(port, after)` function; the simulator's is `PhysicsSim.read_serial`.
3. **Measure where the camera sits on the wrist, and what the fingers report** with and without a block (`WRIST` and `EMPTY` in `k1_agent/blocks.py`).
4. The first runs need a person at STOP.

## What it can't know

- If the log and the lights are both silent, it can't know whether the press or the board failed. It asks for a person.
- A press beside the right one goes unnoticed if that button's chip isn't running: it can't report anything.
- A chip that restarts by itself exactly once, during the press of RST, looks like a working RST.

The code: [`bench.py`](../agent/k1_agent/bench.py) (board), [`blocks.py`](../agent/k1_agent/blocks.py), [`failures.py`](../agent/k1_agent/lab/failures.py).
