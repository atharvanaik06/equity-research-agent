from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from equity_research.models import Calculation, FinancialFact, Formula, Metric

FORMULA_INPUTS = {
    Formula.REVENUE_GROWTH: (Metric.REVENUE,),
    Formula.GROSS_MARGIN: (Metric.GROSS_PROFIT, Metric.REVENUE),
    Formula.OPERATING_MARGIN: (Metric.OPERATING_INCOME, Metric.REVENUE),
    Formula.NET_MARGIN: (Metric.NET_INCOME, Metric.REVENUE),
    Formula.FREE_CASH_FLOW: (Metric.OPERATING_CASH_FLOW, Metric.CAPITAL_EXPENDITURE),
    Formula.FREE_CASH_FLOW_MARGIN: (
        Metric.OPERATING_CASH_FLOW,
        Metric.CAPITAL_EXPENDITURE,
        Metric.REVENUE,
    ),
}


def required_metrics(metrics: list[Metric], formulas: list[Formula]) -> list[Metric]:
    """Combine explicitly requested metrics with the inputs required by each formula."""
    return list(
        dict.fromkeys([*metrics, *(metric for f in formulas for metric in FORMULA_INPUTS[f])])
    )


def _evaluate(formula: Formula, inputs: list[FinancialFact]) -> tuple[Decimal, str, str]:
    """Calculate a supported formula using Decimal inputs and return its value, unit and expression."""
    values = [fact.value for fact in inputs]
    if formula == Formula.REVENUE_GROWTH:
        current, prior = values
        if prior <= 0:
            raise ValueError("Prior revenue must be positive")
        return (current / prior - 1) * 100, "%", "(current revenue / prior revenue - 1) * 100"
    if formula == Formula.FREE_CASH_FLOW:
        cash_flow, capex = values
        if capex < 0:
            raise ValueError("Capital expenditure must be a positive outflow")
        return cash_flow - capex, inputs[0].unit, "operating cash flow - capital expenditure"
    if formula == Formula.FREE_CASH_FLOW_MARGIN:
        cash_flow, capex, revenue = values
        if revenue <= 0 or capex < 0:
            raise ValueError("Invalid revenue or capital expenditure")
        return (cash_flow - capex) / revenue * 100, "%", "free cash flow / revenue * 100"
    numerator, revenue = values
    if revenue <= 0:
        raise ValueError("Revenue must be positive")
    return numerator / revenue * 100, "%", f"{inputs[0].metric.value} / revenue * 100"


def calculate_metrics(
    facts: list[FinancialFact], formulas: list[Formula]
) -> tuple[list[Calculation], list[str]]:
    """Compute ratios using same-company, same-period operands with source IDs."""
    grouped = defaultdict(dict)
    conflicts = set()
    for fact in facts:
        key = (fact.ticker, fact.period_end)
        existing = grouped[key].get(fact.metric)
        if existing and existing != fact:
            conflicts.add((*key, fact.metric))
        grouped[key][fact.metric] = fact

    for ticker, end, metric in conflicts:
        del grouped[ticker, end][metric]

    results: list[Calculation] = []
    gaps = [
        f"{ticker} {end}: conflicting {metric.value} facts."
        for ticker, end, metric in sorted(conflicts)
    ]
    for (ticker, period_end), period in sorted(grouped.items()):
        if not period or all(fact.comparison_only for fact in period.values()):
            continue
        for formula in dict.fromkeys(formulas):
            dependencies = FORMULA_INPUTS[formula]
            inputs = [period[metric] for metric in dependencies if metric in period]
            if len(inputs) != len(dependencies):
                gaps.append(f"{ticker} {period_end}: missing inputs for {formula.value}.")
                continue
            if len({(fact.period_start, fact.unit) for fact in inputs}) != 1:
                gaps.append(f"{ticker} {period_end}: incompatible inputs for {formula.value}.")
                continue
            if not 350 <= (period_end - inputs[0].period_start).days + 1 <= 380:
                gaps.append(f"{ticker} {period_end}: non-annual inputs for {formula.value}.")
                continue
            if len({(fact.filed, fact.accession) for fact in inputs}) != 1:
                gaps.append(f"{ticker} {period_end}: mixed filings for {formula.value}.")
                continue
            if formula == Formula.REVENUE_GROWTH:
                current = inputs[0]
                previous_end = current.period_start - timedelta(days=1)
                previous = grouped.get((ticker, previous_end), {}).get(Metric.REVENUE)
                if previous is None or previous.unit != current.unit:
                    gaps.append(
                        f"{ticker} {period_end}: prior contiguous annual revenue unavailable."
                    )
                    continue
                if not 350 <= (previous.period_end - previous.period_start).days + 1 <= 380:
                    gaps.append(f"{ticker} {period_end}: prior revenue period is not annual.")
                    continue
                if previous.taxonomy_tag != current.taxonomy_tag:
                    gaps.append(
                        f"{ticker} {period_end}: revenue tags differ between growth periods."
                    )
                    continue
                inputs.append(previous)
            try:
                value, unit, expression = _evaluate(formula, inputs)
            except ValueError as exc:
                gaps.append(f"{ticker} {period_end}: {formula.value} unavailable ({exc}).")
                continue
            results.append(
                Calculation(
                    id=f"C-{ticker}-{formula.value}-{period_end.isoformat()}",
                    ticker=ticker,
                    formula=formula,
                    expression=expression,
                    value=value,
                    unit=unit,
                    period_end=period_end,
                    evidence_ids=[fact.id for fact in inputs],
                )
            )
    return results, gaps
