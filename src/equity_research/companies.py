"""Match ticker symbols and legal company names from SEC metadata."""

import re

_LEGAL_SUFFIXES = {
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "co",
    "company",
    "ltd",
    "limited",
    "plc",
    "llc",
    "lp",
    "ag",
    "sa",
    "nv",
}


def _words(text: str) -> list[str]:
    """Normalize company-name text into lowercase word tokens."""
    return re.findall(r"\w+", text.casefold())


def company_mentioned(
    text: str, ticker: str, name: str | None = None, *, ticker_case_sensitive: bool = True
) -> bool:
    """Match a ticker or shortened SEC legal company name in text."""
    if re.search(rf"(?<!\w){re.escape(ticker)}(?!\w)", text):
        return True
    if (
        not ticker_case_sensitive
        and len(ticker) >= 3
        and re.search(rf"(?<!\w){re.escape(ticker)}(?!\w)", text, re.IGNORECASE)
    ):
        return True
    if not name:
        return False
    words = _words(name)
    aliases = [" ".join(words)]
    while len(words) > 1 and words[-1] in _LEGAL_SUFFIXES:
        words.pop()
    aliases.append(" ".join(words))
    normalized = " " + " ".join(_words(text)) + " "
    return any(alias and f" {alias} " in normalized for alias in aliases)
