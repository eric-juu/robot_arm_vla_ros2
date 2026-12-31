"""
The programs and services that can be the agent's brain, in one place. A model is written `harness:model@effort`, for
example claude-code:claude-sonnet-5-6@high; any model id goes, also one that no list here knows.

To add another coding agent's CLI: a runner class like the one in antigravity.py (a subclass of ClaudeCodeRunner) with a
login_status() beside it, a line in HARNESSES, and a section with its settings in config.yaml.
"""
import importlib
from dataclasses import dataclass


@dataclass(frozen=True)
class Harness:
    label: str
    sign_in: str                    # how a person signs in, or the name of the key
    module: str | None = None       # a coding agent's CLI: the module with its runner and login_status()...
    runner: str = ""                # ...the runner class...
    error: str = ""                 # ...and what it raises
    command: str = ""               # its program, unless config.yaml names another
    effort: bool = True             # takes an effort level
    own_cost: bool = False          # says itself what a session cost; the others need the model's price in pricing.yaml
    stops_at_cost: bool = False     # a session can be ended at a spending limit

    @property
    def cli(self) -> bool:
        return self.module is not None

    def load(self):
        """(runner class, error class, login_status) of a CLI."""
        module = importlib.import_module(f"k1_agent.{self.module}")
        return getattr(module, self.runner), getattr(module, self.error), module.login_status


HARNESSES = {
    "claude-code": Harness("Claude Code", "k1-agent login", "claude_code", "ClaudeCodeRunner", "ClaudeCodeError", "claude",
                           own_cost=True, stops_at_cost=True),
    "codex": Harness("Codex", "codex login", "codex", "CodexRunner", "CodexError", "codex"),      # tells its tokens only at the end
    "antigravity": Harness("Antigravity", "agy login", "antigravity", "AntigravityRunner", "AntigravityError", "agy", stops_at_cost=True),
    "anthropic": Harness("Anthropic API", "ANTHROPIC_API_KEY"),
    "openai": Harness("OpenAI API", "OPENAI_API_KEY"),
    "gemini": Harness("Gemini API", "GEMINI_API_KEY", effort=False),
}
CLIS = {name: h for name, h in HARNESSES.items() if h.cli}


def section(name: str) -> str:
    """Its settings in config.yaml."""
    return name.replace("-", "_")


def split(model: str) -> tuple[str, str, str]:
    """"claude-code:opus@high" -> ("claude-code", "opus", "high")."""
    harness, _, rest = model.partition(":")
    name, _, effort = rest.partition("@")
    return harness, name, effort


def remarks(model: str, prices) -> tuple[str, list[str]]:
    """(why this model can't be benchmarked, or "", what to know about its costs before starting)."""
    name, model_id, effort = split(model)
    harness, notes = HARNESSES[name], []
    if effort and not harness.effort:
        return f"{harness.label} takes no effort level here; leave out @{effort}", []
    priced = harness.own_cost or prices.row(model_id) is not None
    if not priced and harness.stops_at_cost:
        return f"{model_id} has no price in pricing.yaml, so {harness.label} can't keep to a spending limit. Add a line for it", []
    if not priced:
        notes.append(f"{model}: no price in pricing.yaml, so its cost stays unknown and it is missing in the cost chart")
    if not harness.stops_at_cost:
        notes.append(f"{model}: {harness.label} can't be stopped at a cost, only {'at the time limit' if harness.cli else 'when it has taken very many turns'}")
    if not effort and harness.effort:
        notes.append(f"{model}: no effort chosen, so {harness.label} uses its own default")
    return "", notes
