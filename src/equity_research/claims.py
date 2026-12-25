import re
from decimal import Decimal

from equity_research.companies import company_mentioned
from equity_research.dates import ISO_DATE, normalize_dates
from equity_research.models import (
    BusinessEvidence,
    Calculation,
    ClaimIssue,
    FinancialFact,
    Formula,
    Metric,
    ReportDraft,
)

_NUMBER = re.compile(
    r"(?<![\w.])(?P<sign>[-+−])?\s*(?P<currency>US\$|\$)?\s*"
    r"(?P<number>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s*(?P<scale>trillion|billion|million|thousand|[TBMK])(?!\w))?"
    r"(?:\s*(?P<unit>%|percent\b|percentage points?\b|basis points?\b|USD\b))?",
    re.IGNORECASE,
)
_FORM_NAME = re.compile(r"\b(?:10-[KQ]|8-K|20-F|6-K)(?:/A)?\b", re.IGNORECASE)
_REFERENCE = r"(?:[FC]-[\w.-]+-\d{4}-\d{2}-\d{2}|B-[0-9a-fA-F]{16})"
_INLINE_REFERENCES = re.compile(rf"\[({_REFERENCE}(?:[\s,;]+{_REFERENCE})*)\](?:\(#[^)]*\))?")
_BARE_REFERENCE = re.compile(rf"(?<![\w-]){_REFERENCE}(?![\w-])")
_CLAUSE = re.compile(r";|\n|(?<=[.!?])\s+(?=[A-Z])")
_SCALES = {
    "t": 10**12,
    "trillion": 10**12,
    "b": 10**9,
    "billion": 10**9,
    "m": 10**6,
    "million": 10**6,
    "k": 10**3,
    "thousand": 10**3,
}
_CONCEPTS = {concept.value.replace("_", " "): concept.value for concept in [*Metric, *Formula]}
_CONCEPTS.update(
    {"fcf": Formula.FREE_CASH_FLOW.value, "fcf margin": Formula.FREE_CASH_FLOW_MARGIN.value}
)
_CONCEPT_PATTERN = re.compile(
    r"\b(?:"
    + "|".join(re.escape(name) for name in sorted(_CONCEPTS, key=len, reverse=True))
    + r")\b",
    re.IGNORECASE,
)


def _numbers(text: str):
    """Extract numeric assertions, normalized units, magnitude and rounding tolerance from text."""
    text = _FORM_NAME.sub(" ", ISO_DATE.sub(" ", normalize_dates(text)))
    for match in _NUMBER.finditer(text):
        digits = match.group("number").replace(",", "")
        value = Decimal(digits)
        if match.group("sign") in {"-", "−"}:
            value = -value
        scale = Decimal(_SCALES.get((match.group("scale") or "").lower(), 1))
        unit = (match.group("unit") or "").lower()
        if match.group("currency") or unit == "usd":
            unit = "USD"
        elif unit in {"%", "percent"}:
            unit = "%"
        elif unit.startswith("basis point"):
            unit = "basis points"
        elif unit.startswith("percentage point"):
            unit = "percentage points"
        decimals = len(digits.partition(".")[2])
        tolerance = scale * Decimal("0.5") * Decimal(10) ** -decimals
        yield value * scale, unit, tolerance, scale


def _assertions(text: str, years: set[int], companies: dict[str, set[str]]):
    """Identify amounts, fiscal years, metric concepts and company mentions in a claim."""
    mentioned_years = {int(value[:4]) for value in ISO_DATE.findall(text)}
    amounts = []
    for number, unit, tolerance, scale in _numbers(text):
        if (
            not unit
            and scale == 1
            and number == number.to_integral_value()
            and 1900 <= number <= 2100
            and number in years
        ):
            mentioned_years.add(int(number))
        else:
            amounts.append((number, unit, tolerance))
    concepts = {_CONCEPTS[match.lower()] for match in _CONCEPT_PATTERN.findall(text)}
    mentions = {
        ticker
        for ticker, names in companies.items()
        if company_mentioned(text, ticker)
        or any(company_mentioned(text, ticker, name) for name in names)
    }
    return amounts, mentioned_years, concepts, mentions


def _grounded_numbers(text: str, evidence: list, companies: dict[str, set[str]]) -> bool:
    """Check numerical assertions against cited evidence, binding clear companies and periods within clauses."""
    text = normalize_dates(text)
    dates = set()
    years = set()
    financial = []
    web_values = []
    filing_values = []
    for item in evidence:
        if isinstance(item, (FinancialFact, Calculation)):
            financial.append(item)
            dates.add(item.period_end.isoformat())
            years.add(item.period_end.year)
            if isinstance(item, FinancialFact):
                dates.update({item.period_start.isoformat(), item.filed.isoformat()})
                years.update({item.period_start.year, item.filed.year})
        elif isinstance(item, BusinessEvidence):
            passages = [(value, unit) for value, unit, _, _ in _numbers(item.excerpt)]
            web_values.extend(passages)
            if (
                item.excerpt_kind == "sec_filing_passage"
                and item.filing_accession
                and item.source_url.startswith("https://www.sec.gov/Archives/edgar/data/")
            ):
                filing_values.extend((item.ticker, value, unit) for value, unit in passages)
            excerpt_dates = ISO_DATE.findall(normalize_dates(item.excerpt))
            dates.update(excerpt_dates)
            years.update(int(value[:4]) for value in excerpt_dates)
            if item.filing_period_end:
                dates.add(item.filing_period_end.isoformat())
                years.add(item.filing_period_end.year)
            if item.published_at:
                dates.add(item.published_at.isoformat())
                years.add(item.published_at.year)
    explicit_dates = set(ISO_DATE.findall(text))
    if not explicit_dates <= dates:
        return False
    _, all_years, all_concepts, all_mentions = _assertions(text, years, companies)
    # Bind a clearly identified company, period and metric at clause level. This
    # allows a single comparison claim to discuss multiple companies and periods.
    for clause in _CLAUSE.split(text):
        amounts, mentioned_years, concepts, mentions = _assertions(clause, years, companies)
        mentioned_years = mentioned_years or all_years
        concepts = concepts or all_concepts
        mentions = mentions or all_mentions
        values = []
        for item in financial:
            concept = item.metric.value if isinstance(item, FinancialFact) else item.formula.value
            if len(concepts) == 1 and concept not in concepts:
                continue
            if len(mentions) == 1 and item.ticker not in mentions:
                continue
            if len(mentioned_years) == 1 and item.period_end.year not in mentioned_years:
                continue
            values.append((item.value, item.unit))
        if not concepts:
            values.extend(web_values)
        elif not financial:
            # An original filing passage can support a reported narrative figure,
            # such as segment sales. Structured calculation claims remain bound
            # to their cited financial values and operands.
            values.extend(
                (value, unit)
                for ticker, value, unit in filing_values
                if len(mentions) != 1 or ticker in mentions
            )
        for number, unit, tolerance in amounts:
            if not any(
                (not unit or unit == measured_unit) and abs(number - actual) <= tolerance
                for actual, measured_unit in values
            ):
                return False
    return True


def evidence_index(state: dict) -> dict[str, FinancialFact | BusinessEvidence | Calculation]:
    """Map financial facts, calculations and business passages by their evidence IDs."""
    return {
        item.id: item
        for item in [*state["facts"], *state["business_evidence"], *state["calculations"]]
    }


def append_limitations(report: ReportDraft, *limitations: str) -> ReportDraft:
    """Add unique report limitations within the structured response limit."""
    combined = list(dict.fromkeys([*limitations, *report.limitations]))[:12]
    return report.model_copy(update={"limitations": combined})


_ISSUE_LIMITATIONS = {
    "unknown_reference": "Claims with unknown evidence references were removed.",
    "unsupported_number": "Claims with unsupported numerical values were removed.",
    "semantic": "Claims without adequate support in the final evidence review were removed.",
}


def claim_issue_limitations(report: ReportDraft, issues: list[ClaimIssue]) -> ReportDraft:
    """Update validator-generated notices to reflect the claim issues still unresolved."""
    report = report.model_copy(
        update={
            "limitations": [
                text for text in report.limitations if text not in _ISSUE_LIMITATIONS.values()
            ]
        }
    )
    return append_limitations(
        report,
        *(
            _ISSUE_LIMITATIONS[kind]
            for kind in _ISSUE_LIMITATIONS
            if any(issue.kind == kind for issue in issues)
        ),
    )


def check_citations(report: ReportDraft, state: dict) -> tuple[ReportDraft, list[ClaimIssue]]:
    """Validate the structured citation list and return recoverable claim issues."""
    index = evidence_index(state)
    companies: dict[str, set[str]] = {}
    for item in index.values():
        ticker = getattr(item, "ticker", None)
        if ticker:
            names = companies.setdefault(ticker, set())
            if name := getattr(item, "company_name", None):
                names.add(name)
    if "request" in state:
        for ticker in state["request"].tickers:
            companies.setdefault(ticker, set())
    claims = []
    issues = []
    for claim in report.claims:
        inline_ids = set(_BARE_REFERENCE.findall(claim.text))
        if not set(claim.evidence_ids) <= index.keys() or not inline_ids <= set(claim.evidence_ids):
            issues.append(
                ClaimIssue(
                    claim=claim,
                    kind="unknown_reference",
                    reason="A citation is absent from the retrieved evidence or structured citation list.",
                )
            )
            continue
        text = _BARE_REFERENCE.sub("", _INLINE_REFERENCES.sub("", claim.text))
        text = re.sub(r"\(\s*\)", "", text).strip()
        cited = [index[identifier] for identifier in claim.evidence_ids]
        # The operands also establish the dates and values underlying derived figures.
        operands = [
            index[identifier]
            for item in cited
            if isinstance(item, Calculation)
            for identifier in item.evidence_ids
            if identifier in index
        ]
        if not text or not _grounded_numbers(text, cited + operands, companies):
            issues.append(
                ClaimIssue(
                    claim=claim,
                    kind="unsupported_number",
                    reason="An amount, unit, company, metric or date could not be matched to cited evidence.",
                )
            )
            continue
        claims.append(claim.model_copy(update={"text": text}))
    report = report.model_copy(update={"claims": claims})
    return claim_issue_limitations(report, issues), issues


def validate_citations(report: ReportDraft, state: dict) -> ReportDraft:
    """Reject unknown references and unsupported numerical values before model review."""
    return check_citations(report, state)[0]
