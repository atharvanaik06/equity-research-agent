"""Annual filing selection and passage extraction for SEC narrative research."""

import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser

from equity_research.dates import ISO_DATE, normalize_dates

FILING_EXCERPT_LIMIT = 3200
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_ANNUAL_MENTION = re.compile(r"\b(?:10[- ]?k|annual\s+(?:reports?|filings?))\b", re.IGNORECASE)
_FILING_YEAR = re.compile(
    r"\b(?:FY\s*|fiscal(?:\s+year)?\s+)((?:19|20)\d{2})\b"
    r"|\b((?:19|20)\d{2})\s+(?:Form\s+)?(?:10[- ]?K|annual\s+report)\b",
    re.IGNORECASE,
)
_PERIOD_ENDS = re.compile(
    r"\b(?:ended|ending|period end(?:s| dates?)?)\s+(?:on\s+)?"
    r"\d{4}-\d{2}-\d{2}(?:\s*(?:,|and|or)\s*\d{4}-\d{2}-\d{2})*",
    re.IGNORECASE,
)
_STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "how",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "the",
    "their",
    "to",
    "was",
    "were",
    "what",
    "which",
    "with",
    "year",
    "annual",
    "report",
    "form",
    "fiscal",
    "10",
    "k",
}


def requested_years(text: str) -> set[int]:
    """Extract four-digit fiscal or calendar years from a research question."""
    return {int(value) for value in _YEAR.findall(text)}


def requested_period_ends(text: str) -> set[date]:
    """Extract explicit annual period end dates from normalized request text."""
    return {
        date.fromisoformat(value)
        for match in _PERIOD_ENDS.finditer(normalize_dates(text))
        for value in ISO_DATE.findall(match.group())
        if _valid_date(value)
    }


def requested_filing_years(text: str) -> set[int]:
    """Prefer named fiscal years and period ends when selecting a filing."""
    periods = requested_period_ends(text)
    explicit = {int(match.group(1) or match.group(2)) for match in _FILING_YEAR.finditer(text)}
    return {period.year for period in periods} | explicit or requested_years(text)


def _valid_date(value: str) -> bool:
    """Check whether a normalized ISO date represents a valid calendar day."""
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def filing_requested(text: str) -> bool:
    """Detect an explicit request for a Form 10-K or annual report."""
    return bool(_ANNUAL_MENTION.search(text))


@dataclass(frozen=True)
class AnnualFiling:
    """Metadata identifying an eligible original annual SEC report."""

    period_end: date
    filed: date
    accession: str
    document: str

    def url(self, cik: int) -> str:
        """Construct the original SEC archive URL from the filing accession and document name."""
        return (
            f"https://www.sec.gov/Archives/edgar/data/{cik}/"
            f"{self.accession.replace('-', '')}/{self.document}"
        )


def annual_filings(submissions: dict, as_of: date) -> list[AnnualFiling]:
    """Read eligible original annual reports from the SEC submissions index."""
    records = []
    fields = ("form", "reportDate", "filingDate", "accessionNumber", "primaryDocument")
    if not all(isinstance(submissions.get(field), list) for field in fields):
        return records
    for form, period, filed, accession, document in zip(
        *(submissions[field] for field in fields), strict=True
    ):
        if form != "10-K":
            continue
        if not (
            isinstance(accession, str)
            and re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession)
            and isinstance(document, str)
            and re.fullmatch(r"[A-Za-z0-9_.-]+\.html?", document, re.IGNORECASE)
        ):
            continue
        try:
            period_end, filing_date = date.fromisoformat(period), date.fromisoformat(filed)
        except (ValueError, TypeError):
            continue
        if period_end <= filing_date <= as_of:
            records.append(AnnualFiling(period_end, filing_date, accession, document))
    return records


class _FilingHTML(HTMLParser):
    """Retain visible text while excluding script, style and hidden Inline XBRL data."""

    _hidden = frozenset({"script", "style", "noscript", "ix:header", "ix:hidden"})
    _void = frozenset(
        {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }
    )
    _blocks = frozenset({"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4"})

    def __init__(self):
        """Initialize the visible-text buffer and hidden-element tracking."""
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag, attrs):
        """Detect hidden elements and preserve spacing at visible block boundaries."""
        attributes = dict(attrs)
        hidden = (
            tag in self._hidden
            or "hidden" in attributes
            or "display:none" in re.sub(r"\s+", "", attributes.get("style") or "").casefold()
        )
        if tag not in self._void and (self.hidden or hidden):
            self.hidden.append(tag)
        elif not self.hidden and tag in self._blocks:
            self.parts.append(" ")

    def handle_startendtag(self, tag, attrs):
        """Preserve spacing for visible self-closing block elements."""
        if tag in self._blocks and not self.hidden:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        """Exit hidden elements and separate visible text blocks when they close."""
        if self.hidden:
            if tag in self.hidden:
                index = len(self.hidden) - 1 - self.hidden[::-1].index(tag)
                del self.hidden[index:]
        elif tag in self._blocks:
            self.parts.append(" ")

    def handle_data(self, data):
        """Collect visible filing text only."""
        if not self.hidden:
            self.parts.append(data)


def filing_text(html: str) -> str:
    """Extract normalized visible narrative text from an SEC filing document."""
    parser = _FilingHTML()
    parser.feed(html)
    parser.close()
    return " ".join("".join(parser.parts).split())


def _terms(text: str) -> set[str]:
    """Extract informative filing-search terms while excluding common words and dates."""
    return {
        word
        for word in re.findall(r"\w+", text.casefold())
        if len(word) > 1 and word not in _STOP_WORDS and not _YEAR.fullmatch(word)
    }


def filing_passages(text: str, queries: list[str]) -> str:
    """Select non-overlapping, relevance-weighted passages for each query."""
    words = text.split()
    chunks = [" ".join(words[i : i + 90]) for i in range(0, len(words), 70)]
    if not chunks:
        return ""
    terms = [_terms(chunk) for chunk in chunks]
    frequency = Counter(word for chunk in terms for word in chunk)
    selected = []
    remaining = FILING_EXCERPT_LIMIT
    for query in queries:
        sought = _terms(query)
        scores = [
            sum(math.log((len(chunks) + 1) / (frequency[word] + 1)) + 1 for word in sought & chunk)
            for chunk in terms
        ]
        ranked = sorted(range(len(chunks)), key=lambda i: scores[i], reverse=True)
        slots = max(1, 5 // len(queries))
        for index in ranked:
            if remaining <= 0 or slots == 0 or scores[index] <= 0:
                break
            if any(abs(index - old) <= 1 for old, _ in selected):
                continue
            passage = chunks[index][: min(700, remaining)]
            selected.append((index, passage))
            remaining -= len(passage) + len(" […] ")
            slots -= 1
    return " […] ".join(passage for _, passage in sorted(selected))
