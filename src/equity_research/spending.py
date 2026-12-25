"""Persistent model-cost reservations for live Streamlit jobs."""

import json
import sqlite3
from datetime import date
from decimal import ROUND_CEILING, Decimal
from functools import lru_cache
from importlib.metadata import distribution

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from equity_research.runtime import BudgetExceeded

NANO = 1_000_000_000


class AppLimits(BaseSettings):
    """Keep web limits independent of CLI evaluation configurations."""

    model_config = SettingsConfigDict(env_prefix="RESEARCH_", extra="ignore")
    allowed_subjects: set[str] = Field(default_factory=set)
    max_run_usd: Decimal = Field(default=Decimal("0.02"), ge=0, le=1000000)
    daily_usd: Decimal = Field(default=Decimal("0.10"), ge=0, le=1000000)
    # Explicit input and output USD per million tokens for private model aliases.
    model_rates: dict[str, tuple[Decimal, Decimal]] = Field(default_factory=dict)


@lru_cache(maxsize=1)
def bundled_rates():
    """Read the installed LiteLLM rate card without importing a network client."""
    path = distribution("litellm").locate_file(
        "litellm/model_prices_and_context_window_backup.json"
    )
    try:
        return json.loads(path.read_bytes(), parse_float=Decimal)
    except (OSError, ValueError):
        return {}


def rates(settings, limits):
    """Return nano-USD per token for this exact model or block unpriced requests."""
    model = settings.model
    if model in limits.model_rates:
        price = tuple(rate * 1000 for rate in limits.model_rates[model])
    else:
        provider, _, name = model.partition("/")
        catalog = bundled_rates()
        entry = catalog.get(model) or catalog.get(name, {})
        if settings.api_base or (
            model not in catalog and entry.get("litellm_provider") != provider
        ):
            entry = {}
        price = tuple(
            Decimal(entry.get(f"{side}_cost_per_token") or 0) * NANO for side in ("input", "output")
        )
    if any(not amount.is_finite() or amount <= 0 for amount in price):
        raise BudgetExceeded(
            "No verified local rate for this model. Configure RESEARCH_MODEL_RATES before live use."
        )
    return price


def daily_usage(db):
    """Include reservations across all workspaces sharing the provider account."""
    return db.execute(
        """SELECT coalesce(sum(amount),0),count(*),count(DISTINCT run_id),
                      coalesce(sum(estimated),0) FROM charges WHERE day=?""",
        (date.today().isoformat(),),
    ).fetchone()


class Spending:
    """Reserve before each attempt. Keep the reservation if pricing is unavailable."""

    def __init__(self, history, run_id, settings, limits):
        self.history = history
        self.run_id = run_id
        self.limits = limits
        self.input_rate, self.output_rate = rates(settings, limits)

    def reserve(self, prompt, output):
        amount = int(
            (prompt * self.input_rate + output * self.output_rate).to_integral_value(
                rounding=ROUND_CEILING
            )
        )
        try:
            with self.history.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                used = db.execute(
                    "SELECT coalesce(sum(amount),0) FROM charges WHERE run_id=?", (self.run_id,)
                ).fetchone()[0]
                if amount + used > self.limits.max_run_usd * NANO:
                    raise BudgetExceeded(
                        "The next model call would exceed the per-question budget. Try a narrower question."
                    )
                if amount + daily_usage(db)[0] > self.limits.daily_usd * NANO:
                    raise BudgetExceeded(
                        "The next model call would exceed the daily budget. It resets at local midnight."
                    )
                return db.execute(
                    """INSERT INTO charges(run_id,day,amount,estimated)
                        VALUES(?,?,?,1)""",
                    (self.run_id, date.today().isoformat(), amount),
                ).lastrowid
        except sqlite3.Error as exc:
            raise BudgetExceeded(
                "Unable to reserve model spending. Check local history storage."
            ) from exc

    def settle(self, reservation, cost):
        if cost is None or cost <= 0:
            return
        amount = int((Decimal(str(cost)) * NANO).to_integral_value(rounding=ROUND_CEILING))
        try:
            with self.history.connection() as db:
                db.execute(
                    "UPDATE charges SET amount=?,estimated=0 WHERE rowid=? AND run_id=?",
                    (amount, reservation, self.run_id),
                )
        except sqlite3.Error as exc:
            raise BudgetExceeded(
                "Unable to confirm the model charge. Its estimate remains reserved."
            ) from exc
