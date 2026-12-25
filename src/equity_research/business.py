from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from equity_research.filings import FILING_EXCERPT_LIMIT, filing_requested, requested_years
from equity_research.models import BusinessEvidence, ResearchRequest
from equity_research.runtime import BudgetExceeded, RunBudget, fetch_json

if TYPE_CHECKING:
    from equity_research.sec import SECResearcher

EXCERPT_LIMIT = 1800
_STOP_WORDS = {"a", "an", "and", "for", "in", "of", "the", "to", "with"}


def normalize_query(query: str) -> str:
    """Normalize whitespace and bound a business search query."""
    return " ".join(query.split())[:400]


def _terms(text: str) -> set[str]:
    """Extract meaningful query terms for passage matching."""
    return {word for word in re.findall(r"\w+", text.casefold()) if word not in _STOP_WORDS}


def _relevant_passages(raw: str, query: str) -> str:
    """Rank overlapping page segments by query-term coverage and retain bounded excerpts."""
    # Rank chunks throughout the page, then retain their original order and wording.
    words = raw.split()
    if not words:
        return ""
    chunks = [" ".join(words[start : start + 100]) for start in range(0, len(words), 80)]
    terms = _terms(query)
    ranked = sorted(
        range(len(chunks)), key=lambda index: len(terms & _terms(chunks[index])), reverse=True
    )
    excerpts = []
    remaining = EXCERPT_LIMIT
    for index in ranked[:3]:
        passage = chunks[index][: min(700, remaining)]
        if passage:
            excerpts.append((index, passage))
            remaining -= len(passage) + len(" […] ")
        if remaining <= 0:
            break
    return " […] ".join(passage for _, passage in sorted(excerpts))


def _source_url(value: str) -> str:
    """Validate and normalize a source URL, removing common tracking parameters."""
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username:
        raise ValueError("Invalid source URL.")
    # Tracking parameters often cause the same article to appear multiple times.
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.casefold().startswith("utm_") and key.casefold() not in {"gclid", "fbclid"}
    ]
    return urlunsplit(
        parts._replace(
            netloc=parts.netloc.lower(), path=parts.path or "/", query=urlencode(query), fragment=""
        )
    )


def _merge_evidence(evidence: dict[str, BusinessEvidence], item: BusinessEvidence) -> None:
    """Merge passages from the same source while preserving stronger filing provenance."""
    existing = evidence.get(item.source_url)
    if not existing:
        evidence[item.source_url] = item
        return
    rank = {"search_snippet": 0, "page_passage": 1, "sec_filing_passage": 2}
    base = max((existing, item), key=lambda value: rank.get(value.excerpt_kind, 0))
    excerpt = base.excerpt
    if existing.excerpt_kind == item.excerpt_kind and item.excerpt not in existing.excerpt:
        limit = FILING_EXCERPT_LIMIT if item.excerpt_kind == "sec_filing_passage" else EXCERPT_LIMIT
        half = (limit - len(" […] ")) // 2
        excerpt = existing.excerpt[:half] + " […] " + item.excerpt[:half]
    evidence[item.source_url] = base.model_copy(
        update={
            "excerpt": excerpt,
            "queries": list(dict.fromkeys([*existing.queries, *item.queries])),
            "published_at": base.published_at or existing.published_at or item.published_at,
        }
    )


class BusinessResearcher:
    """Find business evidence through original filings and live web search."""

    def __init__(self, client: httpx.Client, api_key: str | None):
        """Store the HTTP client and optional Tavily credential."""
        self.client = client
        self.api_key = api_key

    def _search(
        self, query: str, as_of: date, budget: RunBudget | None
    ) -> tuple[list[BusinessEvidence], list[str]]:
        """Search Tavily and return ranked, dated evidence with query-relevant excerpts."""
        try:
            data = fetch_json(
                self.client,
                "POST",
                "https://api.tavily.com/search",
                budget=budget,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "query": query,
                    "search_depth": "basic",
                    "max_results": 5,
                    "include_raw_content": True,
                    "include_answer": False,
                },
            )
            results = data.get("results", [])
            if not isinstance(results, list):
                raise TypeError("Expected a list of search results.")
        except (httpx.HTTPError, ValueError, TypeError, BudgetExceeded) as exc:
            return [], [f"Business search failed for '{query}' ({type(exc).__name__})."]

        evidence = []
        for result in results[:5]:
            try:
                url = _source_url(result["url"])
                raw = result.get("raw_content")
                snippet = result.get("content")
                if isinstance(raw, str) and raw.strip():
                    excerpt = _relevant_passages(raw, query)
                    kind = "page_passage"
                elif isinstance(snippet, str) and snippet.strip():
                    excerpt = snippet.strip()[:EXCERPT_LIMIT]
                    kind = "search_snippet"
                else:
                    continue
                published = result.get("published_date")
                try:
                    published_at = date.fromisoformat(published[:10]) if published else None
                except (TypeError, ValueError):
                    published_at = None
                if published_at and published_at > as_of:
                    continue
                score = result.get("score")
                if not isinstance(score, (float, int)) or not math.isfinite(score):
                    score = None
                title = result.get("title")
                evidence.append(
                    BusinessEvidence(
                        id=f"B-{sha256(url.encode()).hexdigest()[:16]}",
                        title=title[:300] if isinstance(title, str) and title else url,
                        source_url=url,
                        excerpt=excerpt,
                        retrieved_at=datetime.now(UTC),
                        published_at=published_at,
                        queries=[query],
                        relevance_score=score,
                        excerpt_kind=kind,
                    )
                )
            except (AttributeError, KeyError, ValueError, TypeError):
                continue
        evidence.sort(
            key=lambda item: (
                (item.relevance_score if item.relevance_score is not None else 0)
                + 0.05 * (urlsplit(item.source_url).hostname in {"sec.gov", "www.sec.gov"})
            ),
            reverse=True,
        )
        return evidence[:3], [] if evidence else [f"No usable business evidence for '{query}'."]

    def research(
        self,
        queries: list[str],
        as_of: date,
        previous: list[BusinessEvidence],
        *,
        budget: RunBudget | None = None,
        request: ResearchRequest | None = None,
        sec: SECResearcher | None = None,
    ) -> tuple[list[BusinessEvidence], list[str]]:
        """Prefer requested SEC filings, supplement with eligible web searches and merge evidence."""
        unique = {}
        for query in queries:
            normalized = normalize_query(query)
            if normalized:
                unique.setdefault(normalized.casefold(), normalized)
        if not unique:
            return previous, []
        evidence = {item.source_url: item for item in previous}
        gaps: list[str] = []
        if (
            sec
            and request
            and (
                filing_requested(request.question)
                or requested_years(request.question)
                or any(filing_requested(query) for query in unique.values())
            )
        ):
            filing_evidence, filing_gaps = sec.research_filings(
                request, list(unique.values()), budget=budget
            )
            gaps.extend(filing_gaps)
            for item in filing_evidence:
                _merge_evidence(evidence, item)
            # A successful official filing lookup satisfies a filing-specific search.
            # General live-news queries still use Tavily and absent filings fall back.
            if filing_evidence and not filing_gaps:
                covered = {query for item in filing_evidence for query in item.queries}
                unique = {
                    key: query
                    for key, query in unique.items()
                    if query not in covered or not filing_requested(query)
                }
        if not unique:
            return list(evidence.values()), gaps
        if as_of != date.today():
            return list(evidence.values()), [
                *gaps,
                "Historical runs omit live web evidence; eligible SEC filings are available.",
            ]
        if not self.api_key:
            return list(evidence.values()), [*gaps, "Live business search requires TAVILY_API_KEY."]

        with ThreadPoolExecutor(max_workers=min(3, len(unique))) as pool:
            pending = [
                pool.submit(copy_context().run, self._search, query, as_of, budget)
                for query in unique.values()
            ]
            for future in pending:
                items, errors = future.result()
                gaps.extend(errors)
                for item in items:
                    _merge_evidence(evidence, item)
        return sorted(
            evidence.values(), key=lambda item: item.excerpt_kind != "sec_filing_passage"
        ), gaps
