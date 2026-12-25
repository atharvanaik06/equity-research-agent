"""Conservative, deterministic routing and financial answer construction."""

import re
from collections import defaultdict
from datetime import date
from typing import Literal

from equity_research.dates import ISO_DATE, normalize_dates
from equity_research.filings import requested_years
from equity_research.models import (
    Calculation,
    FinancialAnswerSelection,
    FinancialFact,
    Formula,
    Metric,
    ReportClaim,
    ReportDraft,
    ResearchPlan,
    ResearchRequest,
    RoutingDecision,
)

Architecture = Literal["hybrid", "workflow"]
FinancialItem = FinancialFact | Calculation

# Shared aliases used for the graph's existing selective supervisor.
FINANCIAL_CONCEPTS = {concept.value.replace("_", " "): concept for concept in [*Metric, *Formula]}
FINANCIAL_CONCEPTS.update(
    {
        "net sales": Metric.REVENUE,
        "net profit margin": Formula.NET_MARGIN,
        "operating loss margin": Formula.OPERATING_MARGIN,
        "cash from operations": Metric.OPERATING_CASH_FLOW,
        "capital expenditures": Metric.CAPITAL_EXPENDITURE,
        "fcf margin": Formula.FREE_CASH_FLOW_MARGIN,
        "fcf": Formula.FREE_CASH_FLOW,
    }
)


def _concept_pattern(concepts: dict) -> re.Pattern:
    """Match the longest supported financial concept before its component words."""
    return re.compile(
        r"\b(?:"
        + "|".join(re.escape(name) for name in sorted(concepts, key=len, reverse=True))
        + r")\b",
        re.IGNORECASE,
    )


FINANCIAL_CONCEPT_PATTERN = _concept_pattern(FINANCIAL_CONCEPTS)

_FAST_CONCEPTS = {
    **FINANCIAL_CONCEPTS,
    "total net sales": Metric.REVENUE,
    "total revenue": Metric.REVENUE,
    "net revenue": Metric.REVENUE,
    "net sales growth": Formula.REVENUE_GROWTH,
    "sales growth": Formula.REVENUE_GROWTH,
    "year-over-year revenue growth": Formula.REVENUE_GROWTH,
    "year-over-year net sales growth": Formula.REVENUE_GROWTH,
    "operating profit margin": Formula.OPERATING_MARGIN,
    "operating profit": Metric.OPERATING_INCOME,
    "cash flow from operations": Metric.OPERATING_CASH_FLOW,
    "cash from operating activities": Metric.OPERATING_CASH_FLOW,
    "cash provided by operating activities": Metric.OPERATING_CASH_FLOW,
    "purchases of property and equipment": Metric.CAPITAL_EXPENDITURE,
    "cash purchases of property and equipment": Metric.CAPITAL_EXPENDITURE,
    "cash additions to property and equipment": Metric.CAPITAL_EXPENDITURE,
    "cash spending on property and equipment": Metric.CAPITAL_EXPENDITURE,
    "cash pp&e purchases or additions": Metric.CAPITAL_EXPENDITURE,
    "pp&e purchases": Metric.CAPITAL_EXPENDITURE,
    "capex": Metric.CAPITAL_EXPENDITURE,
}
_FAST_CONCEPTS.update(
    {
        name + "s": concept
        for name, concept in tuple(_FAST_CONCEPTS.items())
        if name.endswith("margin")
    }
)
_FAST_CONCEPT_PATTERN = _concept_pattern(_FAST_CONCEPTS)
_QUALITATIVE = re.compile(
    r"\b(?:why|explain|describe|discuss|assess|analyze|analyse|evaluate|drivers?|strategy|"
    r"risks?|demand|management|outlook|competition|competitive|manufacturing|recommend|"
    r"thesis|financial health|implications?|drove|driven|factors?|reasons?|offset|"
    r"business|causes?|impact|forecast|predict)\b",
    re.IGNORECASE,
)
_SCOPE = re.compile(
    r"\b(?:quarter(?:ly|s)?|10-Q|Q[1-4]|ttm|trailing twelve months|non[- ]gaap|adjusted|"
    r"segments?|product[- ]level|geographic|stock price|share price|closing price|market cap|"
    r"per share|eps|ebitda|ebit|p/e|valuation|dcf|discounted cash flow|wacc|dividends?|"
    r"debt|balance sheet|return on (?:equity|assets|capital)|ratio of|cagr|projections?|"
    r"percentage points?|basis points?|difference between|by how much|spread|"
    r"how much (?:higher|lower|more|less|did|has|have)|exceed(?:ed|s)?|above|below|threshold|"
    r"employees?|headcount|customers?|market share|inventory|interest expense|"
    r"tax expense|cash balance|shares outstanding|currency conversion|constant currency)\b",
    re.IGNORECASE,
)
_HISTORICAL = re.compile(
    r"\b(?:as of|available as of|submitted by|filed by|before the filing|point.in.time|"
    r"(?:before|after|since|until|through|from)\s+(?:FY\s*)?(?:19|20)\d{2}|"
    r"(?:prior|previous|preceding)\s+(?:fiscal\s+)?year|"
    r"(?:FY\s*)?(?:19|20)\d{2}\s*(?:[-–]|to)\s*(?:FY\s*)?(?:19|20)\d{2})\b",
    re.IGNORECASE,
)
_UNRESOLVED = re.compile(
    r"\b(?:grow|grew|growth|margins?|cash flows?|profit(?:ability)?|income|sales|revenue|earnings|ratios?|"
    r"costs?|spending|expenses?|assets?|liabilities)\b",
    re.IGNORECASE,
)
_COMPARE = re.compile(
    r"\b(?:compare|comparison|rank|ranking|versus|vs\.?|higher|lower|more|less|faster|"
    r"slower|highest|lowest|largest|smallest|which)\b",
    re.IGNORECASE,
)
_TREND = re.compile(
    r"\b(?:compare|trend|changed?|increase[ds]?|decrease[ds]?|rose|fell|"
    r"improve[ds]?|deteriorate[ds]?)\b",
    re.IGNORECASE,
)
_SIGN = re.compile(r"\b(?:positive|negative|sign)\b", re.IGNORECASE)
_PERIOD_COUNT = re.compile(
    r"\b(?:last|past|previous|over)\s+(one|two|three|four|five|\d+)\s+"
    r"(?:fiscal\s+)?years?\b",
    re.IGNORECASE,
)
_COUNT_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_FINANCIAL_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "at",
    "as",
    "both",
    "by",
    "calendar",
    "calculate",
    "calculated",
    "calculation",
    "company",
    "companies",
    "compare",
    "comparison",
    "compute",
    "consolidated",
    "decrease",
    "decreased",
    "denominator",
    "did",
    "different",
    "divide",
    "divided",
    "dollars",
    "each",
    "end",
    "ended",
    "ending",
    "exact",
    "faster",
    "fell",
    "first",
    "fiscal",
    "for",
    "form",
    "from",
    "gaap",
    "get",
    "give",
    "had",
    "has",
    "higher",
    "highest",
    "how",
    "identify",
    "in",
    "increase",
    "increased",
    "is",
    "it",
    "its",
    "k",
    "last",
    "latest",
    "less",
    "lower",
    "lowest",
    "margin",
    "minus",
    "more",
    "much",
    "negative",
    "net",
    "of",
    "on",
    "or",
    "over",
    "past",
    "percent",
    "percentage",
    "percentages",
    "period",
    "periods",
    "positive",
    "preceding",
    "previous",
    "prior",
    "provide",
    "rank",
    "ranking",
    "rate",
    "rates",
    "report",
    "reported",
    "respectively",
    "rose",
    "s",
    "show",
    "sign",
    "slower",
    "state",
    "subtract",
    "than",
    "the",
    "their",
    "to",
    "total",
    "trend",
    "us",
    "usd",
    "using",
    "value",
    "values",
    "versus",
    "vs",
    "was",
    "were",
    "what",
    "which",
    "with",
    "year",
    "years",
    "zero",
    "annual",
    "filing",
    "filings",
    "statement",
    "statements",
    "available",
    "financial",
    "according",
    "deteriorate",
    "deteriorated",
    "improve",
    "improved",
    "change",
    "changed",
    "direction",
    "one",
    "two",
    "three",
    "four",
    "five",
    "figures",
    "figure",
    "amount",
    "amounts",
    "attributable",
    "shareholder",
    "shareholders",
    "loss",
    "specified",
    "grew",
    "generated",
    "including",
    "before",
    "after",
    "eligible",
    "billion",
    "million",
    "thousand",
}


def _workflow(reason: str) -> tuple[RoutingDecision, None]:
    """Record a request that needs the full research workflow."""
    return RoutingDecision(
        initial_route="multi_agent", final_route="multi_agent", reason=reason
    ), None


def choose_route(
    request: ResearchRequest, *, architecture: Architecture = "hybrid", excel: bool = False
) -> tuple[RoutingDecision, ResearchPlan | None]:
    """Choose a fast plan only for explicit, supported annual financial objectives."""
    question = request.question
    if architecture == "workflow":
        return _workflow("The full multi-agent workflow was selected explicitly.")
    if excel:
        return _workflow("Excel output needs workbook and chart planning.")
    if _SCOPE.search(question):
        return _workflow(
            "The question includes a financial concept or scope requiring further review."
        )
    if _HISTORICAL.search(question):
        return _workflow("The question requires a historical filing-cutoff assessment.")
    if _QUALITATIVE.search(question):
        return _workflow(
            "The question requires qualitative interpretation or an open-ended assessment."
        )
    concepts = list(
        dict.fromkeys(
            _FAST_CONCEPTS[match.casefold()] for match in _FAST_CONCEPT_PATTERN.findall(question)
        )
    )
    if (
        re.search(
            r"\b(?:percentage|percent)\s+(?:change|increase|decrease)\b", question, re.IGNORECASE
        )
        and Formula.REVENUE_GROWTH not in concepts
    ):
        return _workflow("The requested percentage change requires interpretation of the formula.")
    remaining = _FAST_CONCEPT_PATTERN.sub(" ", question)
    for ticker in request.tickers:
        remaining = re.sub(rf"(?<!\w){re.escape(ticker)}(?!\w)", " ", remaining)
    if not concepts or _UNRESOLVED.search(remaining):
        return _workflow("The requested financial objectives are ambiguous or incomplete.")
    plan = ResearchPlan(
        objectives=[question],
        metrics=[concept for concept in concepts if isinstance(concept, Metric)],
        formulas=[concept for concept in concepts if isinstance(concept, Formula)],
        business_queries=[],
    )
    return RoutingDecision(
        initial_route="single_call",
        final_route="single_call",
        reason="Explicit supported annual financial metrics or formulas have a deterministic plan.",
    ), plan


def _concept(item: FinancialItem) -> Metric | Formula:
    """Return the financial concept represented by a fact or calculation."""
    return item.metric if isinstance(item, FinancialFact) else item.formula


def _period_count(question: str, request: ResearchRequest) -> int:
    """Resolve an explicit trailing annual count or the default relevant period count."""
    match = _PERIOD_COUNT.search(question)
    if match:
        value = match.group(1).casefold()
        return _COUNT_WORDS[value] if value in _COUNT_WORDS else int(value)
    if len(request.tickers) == 1 and _TREND.search(question):
        return request.annual_periods
    return 1


def _financial_only_text(request: ResearchRequest, facts: list[FinancialFact]) -> bool:
    """Decline the fast path when the remaining request has an unrecognized objective."""
    remaining = _FAST_CONCEPT_PATTERN.sub(" ", normalize_dates(request.question))
    remaining = ISO_DATE.sub(" ", remaining)
    words = set(re.findall(r"\w+", remaining.casefold()))
    company_words = {
        word
        for fact in facts
        if fact.company_name
        for word in re.findall(r"\w+", fact.company_name.casefold())
    }
    company_words.update(
        word for ticker in request.tickers for word in re.findall(r"\w+", ticker.casefold())
    )
    unknown = {
        word
        for word in words - _FINANCIAL_WORDS - company_words
        if not word.isdigit() and not re.fullmatch(r"fy\d{4}", word)
    }
    return not unknown


def financial_targets(
    request: ResearchRequest,
    plan: ResearchPlan,
    facts: list[FinancialFact],
    calculations: list[Calculation],
) -> tuple[list[str], list[list[str]]] | None:
    """Resolve complete, unambiguous evidence IDs and requested relationships."""
    if not _financial_only_text(request, facts):
        return None
    concepts = [*plan.metrics, *plan.formulas]
    by_key: dict[tuple[str, date, Metric | Formula], FinancialItem] = {}
    for item in [*facts, *calculations]:
        concept = _concept(item)
        if concept not in concepts or item.ticker not in request.tickers:
            continue
        if isinstance(item, FinancialFact) and item.comparison_only:
            continue
        key = (item.ticker, item.period_end, concept)
        if key in by_key:
            return None
        if isinstance(item, FinancialFact):
            if not item.period_end <= item.filed <= request.as_of or item.unit != "USD":
                return None
        elif item.period_end > request.as_of:
            return None
        by_key[key] = item

    try:
        explicitly_dated = {
            date.fromisoformat(value)
            for value in ISO_DATE.findall(normalize_dates(request.question))
        }
    except ValueError:
        return None
    years = requested_years(request.question)
    if explicitly_dated and years - {period.year for period in explicitly_dated}:
        return None
    if not explicitly_dated and len(request.tickers) > 1 and len(years) > 1:
        return None

    wanted_by_ticker: dict[str, list[date]] = {}
    for ticker in request.tickers:
        dates = {
            period
            for symbol, period, _ in by_key
            if symbol == ticker and all((ticker, period, concept) in by_key for concept in concepts)
        }
        if explicitly_dated:
            wanted = dates & explicitly_dated
        elif years:
            wanted = {period for period in dates if period.year in years}
            if {period.year for period in wanted} != years or len(wanted) != len(years):
                return None
        else:
            count = _period_count(request.question, request)
            if count < 1 or len(dates) < count:
                return None
            wanted = set(sorted(dates, reverse=True)[:count])
        if not wanted:
            return None
        wanted_by_ticker[ticker] = sorted(wanted)

    if explicitly_dated and explicitly_dated != {
        day for periods in wanted_by_ticker.values() for day in periods
    }:
        return None

    comparison = bool(_COMPARE.search(request.question)) and len(request.tickers) > 1
    trend = bool(_TREND.search(request.question)) and len(request.tickers) == 1
    if comparison and any(len(periods) != 1 for periods in wanted_by_ticker.values()):
        return None
    if trend and len(wanted_by_ticker[request.tickers[0]]) < 2:
        return None

    selected = [
        by_key[ticker, period, concept]
        for concept in concepts
        for ticker, periods in wanted_by_ticker.items()
        for period in periods
    ]
    groups: dict[Metric | Formula, list[str]] = defaultdict(list)
    if comparison or trend:
        for item in selected:
            groups[_concept(item)].append(item.id)
        if any(not 2 <= len(group) <= 5 for group in groups.values()):
            return None
    if len(selected) + len(groups) > 12:
        return None
    return [item.id for item in selected], list(groups.values())


def _display(item: FinancialItem) -> str:
    """Format a verified amount using its actual financial unit."""
    return f"{item.value:.6f}%" if item.unit == "%" else f"{item.value:,} {item.unit}"


def _description(item: FinancialItem) -> str:
    """Identify a company's verified fiscal-period amount for a comparison."""
    return f"{item.ticker} ({item.period_end.isoformat()}) {_display(item)}"


def render_financial_answer(
    request: ResearchRequest,
    selection: FinancialAnswerSelection,
    expected_ids: list[str],
    expected_groups: list[list[str]],
    index: dict[str, FinancialItem],
) -> ReportDraft:
    """Construct financial prose from a complete, validated model selection."""
    if len(selection.evidence_ids) != len(expected_ids) or set(selection.evidence_ids) != set(
        expected_ids
    ):
        raise ValueError(
            "The financial answer did not select the required company and period rows."
        )
    groups = [group.evidence_ids for group in selection.comparisons]
    if (
        len(groups) != len(expected_groups)
        or {frozenset(group) for group in groups} != {frozenset(group) for group in expected_groups}
        or any(len(group) != len(set(group)) for group in groups)
    ):
        raise ValueError("The financial answer did not select the required comparison rows.")

    claims = []
    for identifier in selection.evidence_ids:
        item = index[identifier]
        label = _concept(item).value.replace("_", " ")
        sign = ""
        if _SIGN.search(request.question):
            direction = "positive" if item.value > 0 else "negative" if item.value < 0 else "zero"
            sign = f" ({direction})"
        claims.append(
            ReportClaim(
                text=f"{item.ticker} {label} for the fiscal year ended {item.period_end} was "
                f"{_display(item)}{sign}.",
                evidence_ids=[identifier],
            )
        )
    for group in groups:
        items = [index[identifier] for identifier in group]
        label = _concept(items[0]).value.replace("_", " ")
        if len({item.ticker for item in items}) == 1:
            ordered = sorted(items, key=lambda item: item.period_end)
            start, end = ordered[0], ordered[-1]
            direction = (
                "increased"
                if end.value > start.value
                else "decreased"
                if end.value < start.value
                else "was unchanged"
            )
            text = (
                f"{start.ticker} {label} {direction} from {_display(start)} for {start.period_end} "
                f"to {_display(end)} for {end.period_end}."
            )
        else:
            ordered = sorted(items, key=lambda item: item.value, reverse=True)
            descriptions = ", ".join(_description(item) for item in ordered)
            leaders = [item.ticker for item in ordered if item.value == ordered[0].value]
            lead = (
                f"{leaders[0]} had the highest {label}"
                if len(leaders) == 1
                else f"{', '.join(leaders)} tied for the highest {label}"
            )
            text = f"{lead}. Highest to lowest: {descriptions}."
        claims.append(ReportClaim(text=text, evidence_ids=group))
    return ReportDraft(
        title=f"Equity research — {', '.join(request.tickers)}", claims=claims, limitations=[]
    )
