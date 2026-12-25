"""Normalize common calendar date representations used in US financial research."""

import re
from calendar import month_abbr, month_name
from datetime import date

ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_MONTHS = {
    name.casefold(): i for names in (month_name, month_abbr) for i, name in enumerate(names) if name
}
_MONTHS["sept"] = 9
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_NATURAL_DATE = re.compile(
    rf"\b(?:(?P<month>{_MONTH})\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?"
    rf"|(?P<day_first>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<month_last>{_MONTH})\.?)"
    r",?\s+(?P<year>\d{4})\b",
    re.IGNORECASE,
)
_US_DATE = re.compile(r"\b(?P<month>\d{1,2})/(?P<day>\d{1,2})/(?P<year>\d{4})\b")


def normalize_dates(text: str) -> str:
    """Convert recognized natural-language and US calendar dates to ISO format."""

    def replace(match):
        """Convert a matched calendar date while preserving invalid date text."""
        groups = match.groupdict()
        month = groups.get("month") or groups["month_last"]
        day = groups.get("day") or groups["day_first"]
        try:
            month_number = int(month) if month.isdigit() else _MONTHS[month.casefold()]
            return date(int(groups["year"]), month_number, int(day)).isoformat()
        except ValueError:
            return match.group(0)

    return _US_DATE.sub(replace, _NATURAL_DATE.sub(replace, text))
