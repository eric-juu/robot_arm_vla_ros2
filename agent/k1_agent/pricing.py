"""
Token counts to US dollars, from pricing.yaml (rates per million tokens).

    prices = Pricing.load()
    prices.cost("claude-opus-5-5", Usage(input=12000, output=800))   # -> 0.064
"""
import datetime
import os

import yaml

from k1_agent.providers.base import Usage

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PRICING = os.path.join(AGENT_DIR, "pricing.yaml")
RATE_KEYS = ("input", "output", "cache_read", "cache_write")



class Spending:
    """What a run's trials have cost so far, against its limit."""

    def __init__(self, max_cost_usd: float | None = None):
        self.max_cost_usd = max_cost_usd
        self.spent = 0.0
        self.unpriced = 0
        self.priced_runs: dict = {}         # model -> [dollars, seconds] of the trials that have a price
        self.unpriced_s: dict = {}          # model -> seconds of the trials that don't

    def count_cost(self, row: dict):
        model, seconds = row.get("model"), row.get("wall_s") or 0.0
        if row.get("cost_usd") is not None:
            self.spent += row["cost_usd"]
            totals = self.priced_runs.setdefault(model, [0.0, 0.0])
            totals[0] += row["cost_usd"]
            totals[1] += seconds
        else:
            self.unpriced += 1
            self.unpriced_s[model] = self.unpriced_s.get(model, 0.0) + seconds

    def estimated(self) -> float:
        """What the trials with no price probably cost. A trial cut off by a timeout never reports its cost but still
        spent money, so it counts at its model's dollars per second, or the dearest model's if it has no priced trial."""
        rates = {m: dollars / seconds for m, (dollars, seconds) in self.priced_runs.items() if seconds}
        dearest = max(rates.values(), default=0.0)
        return sum(seconds * rates.get(m, dearest) for m, seconds in self.unpriced_s.items())

    def over_budget(self) -> bool:
        return self.max_cost_usd is not None and self.spent + self.estimated() >= self.max_cost_usd


class Pricing:

    def __init__(self, models: dict, checked=None):
        self.models = models
        self.checked = checked

    @classmethod
    def load(cls, path: str | None = None) -> "Pricing":
        with open(path or DEFAULT_PRICING, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return cls(data.get("models") or {}, data.get("checked"))

    def row(self, model: str | None) -> dict | None:
        """The price row for a model id; a dated id (gpt-5.5-2026-04-23) matches the longest prefix."""
        if not model:
            return None
        if model in self.models:
            return self.models[model]
        matches = [key for key in self.models if model.startswith(key + "-")]
        return self.models[max(matches, key=len)] if matches else None

    def rates(self, model: str | None, prompt_tokens: int = 0, on: datetime.date | None = None) -> dict | None:
        row = self.row(model)
        if row is None:
            return None
        rates = {k: float(row.get(k, 0.0)) for k in RATE_KEYS}
        on = on or datetime.date.today()
        for change in sorted(row.get("changes") or [], key=lambda c: str(c["from"])):
            start = change["from"]
            start = start if isinstance(start, datetime.date) else datetime.date.fromisoformat(str(start))
            if on >= start:
                rates.update({k: float(v) for k, v in change.items() if k in RATE_KEYS})
        long = row.get("long_context")
        if long and prompt_tokens > long["above"]:
            rates.update({k: float(v) for k, v in long.items() if k in RATE_KEYS})
        return rates

    def cost(self, model: str | None, usage: Usage | None, on: datetime.date | None = None) -> float | None:
        """Dollars for one call, or None when the model has no price row."""
        if usage is None:
            return None
        rates = self.rates(model, usage.prompt_tokens, on)
        if rates is None:
            return None
        return (usage.input * rates["input"] + usage.output * rates["output"] +
                usage.cache_read * rates["cache_read"] + usage.cache_write * rates["cache_write"]) / 1e6
