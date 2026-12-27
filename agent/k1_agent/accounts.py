"""
Which AI accounts this computer can use, for the menus of the Lab and the simulator page. Signing in happens in a
terminal (`k1-agent login`, `codex login`, `agy login`, or an API key in the environment); nothing here asks for or shows a secret.
"""
import os
import shutil

PROVIDERS = {"claude-code": "Claude Code", "codex": "Codex", "antigravity": "Antigravity", "anthropic": "Anthropic API", "openai": "OpenAI API",
             "gemini": "Gemini API"}
KEYS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}
SIGN_IN = {"claude-code": "k1-agent login", "codex": "codex login", "antigravity": "agy login"}
COMMANDS = {"claude-code": "claude", "codex": "codex", "antigravity": "agy"}


def look(config: dict) -> dict:
    """provider -> {label, ready, detail}. Asks the installed programs, which takes a few seconds."""
    from k1_agent import antigravity, claude_code, codex

    found = {}
    for provider, module in (("claude-code", claude_code), ("codex", codex), ("antigravity", antigravity)):
        command = (config.get(provider.replace("-", "_")) or {}).get("command") or COMMANDS[provider]
        ready, detail = False, "not installed on this computer"
        if shutil.which(command):
            try:
                status = module.login_status(command)
                ready = bool(status.get("loggedIn"))
                plan = status.get("subscriptionType")
                detail = (f"signed in, {plan} plan" if plan else "signed in") if ready else \
                    f"not signed in: run {SIGN_IN[provider]} in a terminal"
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
