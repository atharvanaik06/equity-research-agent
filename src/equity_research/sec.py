import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from threading import Lock

import httpx

from equity_research.companies import company_mentioned
from equity_research.filings import (
    AnnualFiling,
    annual_filings,
    filing_passages,
    filing_text,
    requested_filing_years,
    requested_period_ends,
)
from equity_research.models import BusinessEvidence, FinancialFact, Formula, Metric, ResearchRequest
from equity_research.runtime import (
    BudgetExceeded,
    RateLimiter,
    RunBudget,
    fetch_filing_html,
    fetch_json,
    trace_call,
)

TICKER_DIRECTORY_URL = "https://www.sec.gov/files/company_tickers.json"
TAXONOMY_TAGS = {
    Metric.REVENUE: (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
    ),
    Metric.GROSS_PROFIT: ("GrossProfit",),
    Metric.OPERATING_INCOME: ("OperatingIncomeLoss",),
    Metric.NET_INCOME: ("NetIncomeLoss", "ProfitLoss"),
    Metric.OPERATING_CASH_FLOW: ("NetCashProvidedByUsedInOperatingActivities",),
    Metric.CAPITAL_EXPENDITURE: ("PaymentsToAcquirePropertyPlantAndEquipment",),
}
ANNUAL_FORMS = {"10-K", "10-K/A"}


def _annual_candidates(
    company_data: dict,
    ticker: str,
    metric: Metric,
    as_of: date,
    retrieved_at: datetime,
    gaps: list[str],
    period_ends: set[date] | None = None,
) -> dict[date, list[FinancialFact]]:
    """Extract eligible annual USD observations from tagged SEC Company Facts."""
    cik = int(company_data["cik"])
    gaap = company_data.get("facts", {}).get("us-gaap", {})
    candidates = defaultdict(list)
    malformed = False
    for tag in TAXONOMY_TAGS[metric]:
        try:
            observations = gaap.get(tag, {}).get("units", {}).get("USD", [])
            if not isinstance(observations, list):
                raise TypeError("Expected XBRL observations.")
        except (AttributeError, TypeError):
            malformed = True
            continue
        for observation in observations:
            try:
                if observation.get("form") not in ANNUAL_FORMS:
                    continue
                if not all(key in observation for key in ("start", "end", "filed", "accn", "val")):
                    continue
                start = date.fromisoformat(observation["start"])
                end = date.fromisoformat(observation["end"])
                filed = date.fromisoformat(observation["filed"])
                if not (350 <= (end - start).days + 1 <= 380 and end <= filed <= as_of):
                    continue
                if period_ends is not None and end not in period_ends:
                    continue
                accession = observation["accn"]
                value = Decimal(str(observation["val"]))
                if not value.is_finite() or not isinstance(accession, str) or not accession:
                    raise ValueError("Invalid XBRL observation.")
                candidates[end].append(
                    FinancialFact(
                        id=f"F-{ticker}-{metric.value}-{end.isoformat()}",
                        ticker=ticker,
                        metric=metric,
                        value=value,
                        unit="USD",
                        period_start=start,
                        period_end=end,
                        filed=filed,
                        accession=accession,
                        taxonomy_tag=f"us-gaap:{tag}",
                        retrieved_at=retrieved_at,
                        source_url=(
                            f"https://www.sec.gov/Archives/edgar/data/{cik}/"
                            f"{accession.replace('-', '')}/{accession}-index.htm"
                        ),
                        company_name=company_data.get("entityName")
                        if isinstance(company_data.get("entityName"), str)
                        else None,
                    )
                )
            except (AttributeError, KeyError, TypeError, ValueError, InvalidOperation):
                malformed = True
    if malformed:
        gaps.append(f"{ticker}: malformed {metric.value} observations were skipped.")
    return candidates


def _select_latest(
    candidates: dict[date, list[FinancialFact]], gaps: list[str]
) -> list[FinancialFact]:
    """Select the latest unambiguous filing observation for each reporting period."""
    selected = []
    for end, observations in sorted(candidates.items(), reverse=True):
        tags = TAXONOMY_TAGS[observations[0].metric]

        def rank(fact, tags=tags):
            """Rank financial observations by filing date and preferred taxonomy."""
            return fact.filed, -tags.index(fact.taxonomy_tag.split(":")[-1])

        latest_rank = max(map(rank, observations))
        latest = [fact for fact in observations if rank(fact) == latest_rank]
        if len({(fact.period_start, fact.value) for fact in latest}) > 1:
            fact = latest[0]
            gaps.append(f"{fact.ticker} {end}: conflicting {fact.metric.value} observations.")
            continue
        selected.append(max(latest, key=lambda fact: fact.accession))
    return selected


def annual_facts(
    company_data: dict,
    ticker: str,
    metric: Metric,
    as_of: date,
    retrieved_at: datetime | None = None,
) -> list[FinancialFact]:
    """Select unambiguous standalone annual USD facts available at the requested date."""
    gaps: list[str] = []
    return _select_latest(
        _annual_candidates(
            company_data, ticker, metric, as_of, retrieved_at or datetime.now(UTC), gaps
        ),
        gaps,
    )


def _report_dates(filings: dict, as_of: date) -> set[date]:
    """Read eligible annual fiscal period ends from SEC filing metadata."""
    dates = set()
    for form, report, filed in zip(
        filings["form"], filings["reportDate"], filings["filingDate"], strict=True
    ):
        if form in ANNUAL_FORMS and report and date.fromisoformat(filed) <= as_of:
            end = date.fromisoformat(report)
            if end <= date.fromisoformat(filed):
                dates.add(end)
    return dates


def _align_filings(
    facts: list[FinancialFact], candidates: dict[Metric, dict[date, list[FinancialFact]]]
) -> list[FinancialFact]:
    """Use a common filing when it confirms every selected value and period."""
    by_period = defaultdict(list)
    for fact in facts:
        by_period[fact.period_end].append(fact)
    aligned = []
    for period_facts in by_period.values():
        compatible = []
        for fact in period_facts:
            by_filing = defaultdict(list)
            for candidate in candidates[fact.metric][fact.period_end]:
                if candidate.taxonomy_tag == fact.taxonomy_tag:
                    by_filing[candidate.filed, candidate.accession].append(candidate)
            compatible.append(
                {
                    filing: observations
                    for filing, observations in by_filing.items()
                    if {(item.value, item.period_start) for item in observations}
                    == {(fact.value, fact.period_start)}
                }
            )
        common = set.intersection(*(set(items) for items in compatible))
        if common:
            filing = max(common)
            aligned.extend(
                items[filing][0].model_copy(update={"comparison_only": fact.comparison_only})
                for items, fact in zip(compatible, period_facts, strict=True)
            )
        else:
            aligned.extend(period_facts)
    return aligned


class SECResearcher:
    """Retrieve, cache and align EDGAR financial facts and original annual-report passages."""

    def __init__(self, client: httpx.Client, user_agent: str, cache_ttl: float = 300):
        """Initialize the SEC client, contact identity, caches and shared rate limiter."""
        self.client = client
        self.user_agent = user_agent
        self.cache_ttl = cache_ttl
        self._cache: dict[str, tuple[float, datetime, dict]] = {}
        self._filing_cache: dict[str, tuple[float, datetime, str]] = {}
        self._cache_lock = Lock()
        self._url_locks: dict[str, Lock] = {}
        self._limiter = RateLimiter(5)

    def _get(
        self, url: str, budget: RunBudget | None, refresh: bool = False
    ) -> tuple[datetime, dict]:
        """Fetch and cache SEC JSON responses with per-URL concurrency control."""
        with self._cache_lock:
            lock = self._url_locks.setdefault(url, Lock())
        with lock:
            cached = self._cache.get(url)
            if cached and not refresh and time.monotonic() - cached[0] < self.cache_ttl:
                with trace_call(
                    budget, "SEC cache hit", run_type="tool", inputs={"url": url}
                ) as span:
                    span.finish({"retrieved_at": cached[1]})
                return cached[1], cached[2]
            data = fetch_json(
                self.client,
                "GET",
                url,
                budget=budget,
                limiter=self._limiter,
                headers={"User-Agent": self.user_agent},
            )
            retrieved_at = datetime.now(UTC)
            self._cache[url] = (time.monotonic(), retrieved_at, data)
            return retrieved_at, data

    def company_names(self) -> dict[str, str]:
        """Supply ticker and issuer names for the optional company search."""
        _, data = self._get(TICKER_DIRECTORY_URL, None)
        return {entry["ticker"].upper(): entry["title"] for entry in data.values()}

    def ticker_directory(
        self, budget: RunBudget | None = None, refresh: bool = False
    ) -> dict[str, int]:
        """Resolve current SEC-listed tickers to company identification numbers."""
        _, data = self._get(TICKER_DIRECTORY_URL, budget, refresh)
        return {entry["ticker"].upper(): int(entry["cik_str"]) for entry in data.values()}

    def _get_filing_text(self, url: str, budget: RunBudget | None) -> tuple[datetime, str]:
        """Stream, extract and cache the visible text of an original SEC filing."""
        with self._cache_lock:
            lock = self._url_locks.setdefault(url, Lock())
        with lock:
            cached = self._filing_cache.get(url)
            if cached and time.monotonic() - cached[0] < self.cache_ttl:
                with trace_call(
                    budget, "SEC filing cache hit", run_type="tool", inputs={"url": url}
                ) as span:
                    span.finish({"retrieved_at": cached[1]})
                return cached[1], cached[2]
            html = fetch_filing_html(
                self.client,
                url,
                user_agent=self.user_agent,
                budget=budget,
                limiter=self._limiter,
            )
            text = filing_text(html)
            retrieved_at = datetime.now(UTC)
            self._filing_cache[url] = (time.monotonic(), retrieved_at, text)
            return retrieved_at, text

    def _select_annual_filings(
        self,
        filings: dict,
        years: set[int],
        period_ends: set[date],
        as_of: date,
        count: int,
        budget: RunBudget | None,
    ) -> list[AnnualFiling]:
        """Select eligible original reports for the requested fiscal years and dates."""
        records = annual_filings(filings["recent"], as_of)
        eligible_years = {year for year in years if year <= as_of.year}
        dated_years = {end.year for end in period_ends}

        def matches(record):
            """Check whether a filing matches an eligible requested year and period end."""
            return record.period_end.year in eligible_years and (
                record.period_end.year not in dated_years or record.period_end in period_ends
            )

        files = sorted(filings.get("files", []), key=lambda item: item["filingTo"], reverse=True)
        for item in files:
            available_years = {record.period_end.year for record in records if matches(record)}
            if (years and eligible_years <= available_years) or (not years and records):
                break
            if date.fromisoformat(item["filingFrom"]) > as_of:
                continue
            if years and date.fromisoformat(item["filingTo"]).year < min(eligible_years):
                break
            name = item["name"]
            if not isinstance(name, str) or "/" in name or not name.endswith(".json"):
                continue
            _, older = self._get(f"https://data.sec.gov/submissions/{name}", budget)
            records.extend(annual_filings(older, as_of))
        records.sort(key=lambda record: (record.period_end, record.filed), reverse=True)
        if not years:
            return records[:1]
        selected = {}
        for record in records:
            if matches(record):
                key = (
                    record.period_end
                    if record.period_end.year in dated_years
                    else record.period_end.year
                )
                selected.setdefault(key, record)
        return list(selected.values())[:count]

    def research_filings(
        self,
        request: ResearchRequest,
        queries: list[str],
        *,
        budget: RunBudget | None = None,
    ) -> tuple[list[BusinessEvidence], list[str]]:
        """Retrieve original annual-report passages, including historical filing cutoffs."""
        if not queries:
            return [], []
        if not self.user_agent:
            return [], ["SEC filing research requires RESEARCH_SEC_USER_AGENT."]
        try:
            _, directory = self._get(TICKER_DIRECTORY_URL, budget)
            entries = {entry["ticker"].upper(): entry for entry in directory.values()}
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, BudgetExceeded):
            return [], ["SEC ticker directory unavailable for annual report research."]

        evidence, gaps = [], []
        question_years = requested_filing_years(request.question)
        question_period_ends = requested_period_ends(request.question)
        for ticker in request.tickers:
            try:
                entry = entries[ticker]
                cik = int(entry["cik_str"])
                _, data = self._get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", budget)
                name = data.get("name") or entry.get("title")
                name = name if isinstance(name, str) else None
                relevant = [
                    query
                    for query in queries
                    if company_mentioned(query, ticker, name, ticker_case_sensitive=False)
                ]
                if not relevant:
                    relevant = queries if len(request.tickers) == 1 else [request.question]
                query_years = set().union(*(requested_filing_years(query) for query in relevant))
                years = (
                    (query_years & question_years or question_years)
                    if question_years
                    else query_years
                )
                query_period_ends = set().union(
                    *(requested_period_ends(query) for query in relevant)
                )
                period_ends = {
                    end
                    for end in (
                        query_period_ends & question_period_ends
                        or question_period_ends
                        or query_period_ends
                    )
                    if end.year in years
                }
                records = self._select_annual_filings(
                    data["filings"],
                    years,
                    period_ends,
                    request.as_of,
                    request.annual_periods,
                    budget,
                )
                if not records:
                    gaps.append(f"{ticker}: no eligible original annual report found.")
                    continue
                missing = years - {record.period_end.year for record in records}
                if missing:
                    gaps.append(f"{ticker}: annual reports not retrieved for {sorted(missing)}.")
            except (
                httpx.HTTPError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                BudgetExceeded,
            ):
                gaps.append(f"{ticker}: SEC annual filing index unavailable.")
                continue
            for record in records:
                url = record.url(cik)
                try:
                    retrieved_at, text = self._get_filing_text(url, budget)
                    excerpt = filing_passages(text, relevant)
                    if not excerpt:
                        raise ValueError("No query-relevant filing passages.")
                    evidence.append(
                        BusinessEvidence(
                            id=f"B-{sha256(url.encode()).hexdigest()[:16]}",
                            title=f"{ticker} Form 10-K, fiscal year ended {record.period_end}",
                            source_url=url,
                            excerpt=excerpt,
                            retrieved_at=retrieved_at,
                            published_at=record.filed,
                            queries=relevant,
                            excerpt_kind="sec_filing_passage",
                            ticker=ticker,
                            company_name=name,
                            filing_period_end=record.period_end,
                            filing_accession=record.accession,
                        )
                    )
                except (httpx.HTTPError, ValueError, TypeError, BudgetExceeded):
                    gaps.append(f"{ticker}: filing passage unavailable for {record.period_end}.")
        return evidence, gaps

    def _filing_periods(
        self, cik: int, as_of: date, count: int, budget: RunBudget | None, refresh: bool
    ) -> set[date]:
        """Find recent eligible fiscal periods, consulting archived submission indexes when needed."""
        url = f"https://data.sec.gov/submissions/CIK{cik:010d}.json"
        _, data = self._get(url, budget, refresh)
        filings = data["filings"]
        dates = _report_dates(filings["recent"], as_of)
        # Older submission index files are needed for historical research dates.
        files = sorted(filings.get("files", []), key=lambda item: item["filingTo"], reverse=True)
        for item in files:
            if len(dates) >= count:
                break
            if date.fromisoformat(item["filingFrom"]) > as_of:
                continue
            name = item["name"]
            if not isinstance(name, str) or "/" in name or not name.endswith(".json"):
                continue
            _, older = self._get(f"https://data.sec.gov/submissions/{name}", budget, refresh)
            dates.update(_report_dates(older, as_of))
        return set(sorted(dates, reverse=True)[:count])

    def _research_company(
        self,
        ticker: str,
        cik: int,
        request: ResearchRequest,
        metrics: list[Metric],
        growth: bool,
        budget: RunBudget | None,
        refresh: bool,
    ) -> tuple[list[FinancialFact], list[str]]:
        """Retrieve and align one company's requested annual financial observations."""
        gaps: list[str] = []
        try:
            url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
            retrieved_at, data = self._get(url, budget, refresh)
            if int(data["cik"]) != cik:
                raise ValueError("Unexpected CIK in company facts response.")
            if not data.get("facts", {}).get("us-gaap"):
                return [], [f"{ticker}: US-GAAP company facts are unavailable."]
        except (
            httpx.HTTPError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            BudgetExceeded,
        ) as exc:
            return [], [f"SEC data unavailable for {ticker} ({type(exc).__name__}: {exc})."]

        count = request.annual_periods + int(growth)
        try:
            ends = self._filing_periods(cik, request.as_of, count, budget, refresh)
            if not ends:
                raise ValueError("No eligible annual filing dates.")
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, BudgetExceeded):
            ends = None
            gaps.append(f"{ticker}: fiscal filing dates unavailable; inferred from annual facts.")

        # The fallback considers all supported concepts, including years with no revenue tag.
        complete_calendar = ends is not None and len(ends) >= count
        concepts = metrics if complete_calendar else list(Metric)
        candidates = {
            metric: _annual_candidates(
                data,
                ticker,
                metric,
                request.as_of,
                retrieved_at,
                gaps,
                ends if complete_calendar else None,
            )
            for metric in concepts
        }
        if not complete_calendar:
            inferred = {end for observations in candidates.values() for end in observations}
            if ends:
                prior = sorted((end for end in inferred if end < min(ends)), reverse=True)
                supplemental = prior[: count - len(ends)]
                if supplemental:
                    gaps.append(f"{ticker}: earlier comparison periods inferred from annual facts.")
                    ends.update(supplemental)
            else:
                ends = set(sorted(inferred, reverse=True)[:count])
        ordered_ends = sorted(ends, reverse=True)
        target_ends = set(ordered_ends[: request.annual_periods])
        comparison_ends = set(ordered_ends[request.annual_periods :]) if growth else set()

        facts: list[FinancialFact] = []
        for metric in metrics:
            observations = _select_latest(candidates[metric], gaps)
            matched = [fact for fact in observations if fact.period_end in target_ends]
            facts.extend(matched)
            if growth and metric == Metric.REVENUE:
                facts.extend(
                    fact.model_copy(update={"comparison_only": True})
                    for fact in observations
                    if fact.period_end in comparison_ends
                )
            if len(matched) < request.annual_periods:
                gaps.append(
                    f"{ticker}: {metric.value} available for {len(matched)} of "
                    f"{request.annual_periods} requested annual periods."
                )
        return _align_filings(facts, candidates), gaps

    def research(
        self,
        request: ResearchRequest,
        metrics: list[Metric],
        formulas: list[Formula] | None = None,
        *,
        budget: RunBudget | None = None,
        refresh: bool = False,
    ) -> tuple[list[FinancialFact], list[str]]:
        """Resolve tickers and retrieve supported financial facts concurrently for each company."""
        if not metrics:
            return [], []
        if not self.user_agent:
            return [], ["SEC research requires RESEARCH_SEC_USER_AGENT with a contact email."]

        try:
            companies = self.ticker_directory(budget, refresh)
        except (
            httpx.HTTPError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            BudgetExceeded,
        ) as exc:
            return [], [f"SEC ticker directory unavailable ({type(exc).__name__}: {exc})."]

        growth = Formula.REVENUE_GROWTH in (formulas or [])
        facts, gaps = [], []
        jobs = [(ticker, companies.get(ticker)) for ticker in request.tickers]
        with ThreadPoolExecutor(max_workers=min(3, len(jobs))) as pool:
            pending = []
            for ticker, cik in jobs:
                if cik is None:
                    gaps.append(f"{ticker}: ticker not found in the current SEC directory.")
                    continue
                pending.append(
                    pool.submit(
                        copy_context().run,
                        self._research_company,
                        ticker,
                        cik,
                        request,
                        list(dict.fromkeys(metrics)),
                        growth,
                        budget,
                        refresh,
                    )
                )
            for future in pending:
                company_facts, company_gaps = future.result()
                facts.extend(company_facts)
                gaps.extend(company_gaps)
        return facts, gaps
