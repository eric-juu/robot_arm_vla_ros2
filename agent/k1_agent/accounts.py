"""
Which AI accounts this computer can use, for the menus of the Lab and the simulator page. Signing in happens in a
terminal (`k1-agent login`, `codex login`, `agy login`, or an API key in the environment); nothing here asks for or shows a secret.
"""
import os
import shutil

from k1_agent.harnesses import CLIS, HARNESSES, section

PROVIDERS = {name: h.label for name, h in HARNESSES.items()}
KEYS = {name: h.sign_in for name, h in HARNESSES.items() if not h.cli}


def look(config: dict) -> dict:
    """provider -> {label, ready, detail}. Asks the installed programs, which takes a few seconds."""
    found = {}
    for provider, harness in CLIS.items():
        command = (config.get(section(provider)) or {}).get("command") or harness.command
        ready, detail = False, "not installed on this computer"
        if shutil.which(command):
            try:
                status = harness.load()[2](command)
                ready = bool(status.get("loggedIn"))
                plan = status.get("subscriptionType")
                detail = (f"signed in, {plan} plan" if plan else "signed in") if ready else \
                    f"not signed in: run {harness.sign_in} in a terminal"
            except Exception as e:
                detail = str(e)[:200]
        found[provider] = {"label": PROVIDERS[provider], "ready": ready, "detail": detail}
    for provider, name in KEYS.items():
        ready = bool(os.environ.get(name))
        found[provider] = {"label": PROVIDERS[provider], "ready": ready,
                           "detail": "key set" if ready else f"set {name} before starting"}
    return found


def models(config: dict, accounts: dict) -> list[dict]:
    """The models to offer (`lab_models` in config.yaml): {model, ready, detail}, usable or not."""
    from k1_agent.evals.evaluate import parse_model

    offered = []
    for text in config.get("lab_models") or []:
        spec = parse_model(text)
        account = accounts[spec.provider]
        offered.append({"model": spec.label, "ready": account["ready"], "detail": account["detail"]})
    return offered
