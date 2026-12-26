"""
The failure log: which failures come back, and what to do about each. No AI and nothing new is saved: it is worked out
from the runs and self-running tests the Lab has on disk (Store), the same way every time.

A failure alone isn't worth a skill. One that came REPEATED times and is still there in the latest attempts is. Left out:
runs whose note starts with INVALID, trials that broke off, the blind saved poses (they are meant to miss) and boards
that were given a fault on purpose.
"""
from k1_agent.bench import SKIPPED, WORKED
from k1_agent.lab.store import Store

REPEATED = 3
CLEAN = 3                   # attempts in the latest run without the failure, before it counts as gone
FALSE_CLAIM = "said it worked, but it didn't"


def _attempts(store: Store):
    """Every attempt: (when, run, task, who, kinds of failure, skills version)."""
    suites = {s["id"]: s["note"] for s in store.suite_runs()}
    runs = [store.run(r["id"]) for r in store.runs()] + [store.run(r) for s in suites for r in store.suite_run(s)["runs"]]
    for run in runs:
        if run["note"].startswith("INVALID") or suites.get(run.get("suite"), "").startswith("INVALID"):
            continue
        spec = run["experiment"]
        for row in run["rows"]:
            if not row.get("error") and row["model"] != "taught":
                kinds = [] if row["ok"] else [row["outcome"]] + ([FALSE_CLAIM] if row.get("claimed") else [])
                yield run.get("suite") or run["id"], f"{spec['scene']}/{spec['target']}", row["model"], kinds, run["versions"].get("skills")
    for test in store.benches():
        if not test.get("fault") and test["status"] != "running":
            for row in test["steps"]:
                task = f"board test/{row['button']}" if test["kind"] == "board" else f"block practice/{row['action']}"
                yield test["id"], task, "no AI", [] if row["result"] in (WORKED, SKIPPED) else [row["result"]], test["versions"].get("skills")


def failures(store: Store, skills: str | None = None) -> list[dict]:
    """The log, what needs work first. `skills`: the library's version now, to say what should be tried again."""
    attempts = sorted(_attempts(store), key=lambda a: a[0])
    tasks: dict[str, list] = {}
    for attempt in attempts:
        tasks.setdefault(attempt[1], []).append(attempt)
    found = []
    for task, tries in tasks.items():
        latest = [t for t in tries if t[0] == tries[-1][0] and t[2] != "exact"] or [t for t in tries if t[0] == tries[-1][0]]
        for kind in sorted({k for t in tries for k in t[3]}):
            hits = [t for t in tries if kind in t[3]]
            now = sum(kind in t[3] for t in latest)
            entry = {"task": task, "kind": kind, "times": len(hits), "attempts": len(tries), "who": sorted({t[2] for t in hits}),
                     "last": hits[-1][0], "latest": f"{now} of {len(latest)}", "retest": bool(skills and latest[-1][4] != skills)}
            if any(t[2] == "exact" for t in hits):
                entry["advice"], entry["order"] = "Perfect sight fails too: check the setup, the motion or the simulator, not the skill", 0
            elif not now and len(latest) >= CLEAN:
                entry["advice"], entry["order"] = "Looks solved", 3
            elif len(hits) >= REPEATED:
                entry["advice"], entry["order"] = "Comes back: find the cause, then fix or write a skill", 1
            else:
                entry["advice"], entry["order"] = "Watch it: too rare to act on", 2
            entry["retest"] = entry["retest"] and entry["order"] != 3
            found.append(entry)
    found.sort(key=lambda e: (e["order"], -e["times"], e["task"]))
    return [{k: v for k, v in e.items() if k != "order"} for e in found]
