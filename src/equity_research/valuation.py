import math

import numpy_financial as npf
from pydantic import ConfigDict, Field, model_validator

from equity_research.models import Schema


class DCFInputs(Schema):
    # Explicit cash flow, discount rate, growth, debt and share-count assumptions for a DCF.
    annual_free_cash_flows: list[float] = Field(min_length=1, max_length=20)
    discount_rate: float = Field(gt=0, allow_inf_nan=False)
    terminal_growth: float = Field(gt=-1, allow_inf_nan=False)
    net_debt: float = Field(allow_inf_nan=False)
    shares_outstanding: float = Field(gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_assumptions(self):
        """Validate finite forecast values and a discount rate above terminal growth."""
        if not all(math.isfinite(value) for value in self.annual_free_cash_flows):
            raise ValueError("All cash flows must be finite.")
        if self.annual_free_cash_flows[-1] <= 0:
            raise ValueError("Terminal-year free cash flow must be positive.")
        if self.discount_rate <= self.terminal_growth:
            raise ValueError("Discount rate must exceed terminal growth.")
        return self


class DCFResult(Schema):
    # Discounted cash flow valuation outputs for enterprise, equity and per-share value.
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    assumptions: DCFInputs
    present_value_of_forecasts: float
    terminal_value: float
    present_value_of_terminal_value: float
    enterprise_value: float
    equity_value: float
    implied_value_per_share: float


def discounted_cash_flow(inputs: DCFInputs) -> DCFResult:
    """Gordon growth DCF for explicit, annual unlevered FCF assumptions."""
    rate = inputs.discount_rate
    growth = inputs.terminal_growth
    flows = inputs.annual_free_cash_flows
    try:
        terminal = flows[-1] * (1 + growth) / (rate - growth)
        pv_flows = float(npf.npv(rate, [0.0, *flows]))
        pv_terminal = terminal * (1 + rate) ** -len(flows)
    except OverflowError as exc:
        raise ValueError("DCF assumptions exceed supported numerical range.") from exc
    enterprise = pv_flows + pv_terminal
    equity = enterprise - inputs.net_debt
    per_share = equity / inputs.shares_outstanding
    if not all(
        math.isfinite(value)
        for value in (terminal, pv_flows, pv_terminal, enterprise, equity, per_share)
    ):
        raise ValueError("DCF assumptions exceed supported numerical range.")
    return DCFResult(
        assumptions=inputs,
        present_value_of_forecasts=pv_flows,
        terminal_value=terminal,
        present_value_of_terminal_value=pv_terminal,
        enterprise_value=enterprise,
        equity_value=equity,
        implied_value_per_share=per_share,
    )
