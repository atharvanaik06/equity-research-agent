"""Reproducible synthetic research cases and a one-call reporting baseline."""

import json
import re
import time
from dataclasses import dataclass
from datetime import date
from types import SimpleNamespace

import httpx

from equity_research.business import BusinessResearcher
from equity_research.calculations import calculate_metrics, required_metrics
from equity_research.claims import validate_citations
from equity_research.config import Settings
from equity_research.models import (
    Formula,
    ReportClaim,
    ReportDraft,
    ResearchPlan,
    ResearchRequest,
    ResearchResult,
)
from equity_research.providers import LiteLLMProvider, ProviderError
from equity_research.runtime import BudgetExceeded, RunBudget
from equity_research.sec import SECResearcher
from equity_research.workflow import (
    WRITER_INSTRUCTIONS,
    ResearchWorkflow,
    evidence_payload,
    known_gaps,
)


@dataclass(frozen=True)
class ExpectedFinding:
    """A synthetic answer criterion with expected evidence and text patterns."""

    evidence_id: str
    patterns: tuple[str, ...]
    example: str

    def matches(self, claim: ReportClaim) -> bool:
        """Check whether a report claim satisfies all expected patterns and cites the correct evidence."""
        return self.evidence_id in claim.evidence_ids and all(
            re.search(pattern, claim.text, re.IGNORECASE) for pattern in self.patterns
        )


@dataclass(frozen=True)
class BenchmarkCase:
    """A synthetic research request, fixed retrieval plan and expected findings."""

    name: str
    request: ResearchRequest
    plan: ResearchPlan
    expected: tuple[ExpectedFinding, ...]


def _financial_case(name, question, formulas, expected, tickers=None):
    """Build a financial benchmark case with a fixed historical cutoff."""
    return BenchmarkCase(
        name,
        ResearchRequest(
            question=question,
            tickers=tickers or ["ACME"],
            annual_periods=2,
            as_of=date(2025, 12, 31),
        ),
        ResearchPlan(objectives=[question], metrics=[], formulas=formulas, business_queries=[]),
        tuple(expected),
    )


def _finding(formula, year, metric_pattern, value, ticker="ACME"):
    """Build a numerical finding with currency or percentage matching rules."""
    unit = " USD" if formula == Formula.FREE_CASH_FLOW else "%"
    if formula == Formula.FREE_CASH_FLOW:
        number = rf"(?:\$\s*{value}(?:\.0+)?\b|\b{value}(?:\.0+)?\s*USD\b)"
    else:
        number = rf"(?<![\d.]){value}(?:\.0+)?\s*%(?![\d.])"
    return ExpectedFinding(
        f"C-{ticker}-{formula.value}-{year}-12-31",
        (rf"\b{ticker}\b", rf"\b{year}\b", metric_pattern, number),
        f"{ticker} {metric_pattern} was {value}{unit} for {year}-12-31.",
    )


def benchmark_cases() -> list[BenchmarkCase]:
    """Return the four synthetic cases used to exercise both architectures."""
    from hashlib import sha256

    strategy_url = "https://example.com/acme/strategy"
    strategy_id = f"B-{sha256(strategy_url.encode()).hexdigest()[:16]}"
    return [
        _financial_case(
            "annual_growth",
            "State ACME's revenue growth rates for 2023 and 2024, with annual period end dates.",
            [Formula.REVENUE_GROWTH],
            [
                _finding(Formula.REVENUE_GROWTH, 2023, "revenue growth", 25),
                _finding(Formula.REVENUE_GROWTH, 2024, "revenue growth", 50),
            ],
        ),
        _financial_case(
            "cash_flow",
            "State ACME's 2024 free cash flow in USD and free cash flow margin.",
            [Formula.FREE_CASH_FLOW, Formula.FREE_CASH_FLOW_MARGIN],
            [
                _finding(Formula.FREE_CASH_FLOW, 2024, "free cash flow", 30),
                _finding(Formula.FREE_CASH_FLOW_MARGIN, 2024, "free cash flow margin", 20),
            ],
        ),
        _financial_case(
            "company_comparison",
            "State ACME and BETA's 2024 operating margins with annual period end dates.",
            [Formula.OPERATING_MARGIN],
            [
                _finding(Formula.OPERATING_MARGIN, 2024, "operating margin", 20),
                _finding(Formula.OPERATING_MARGIN, 2024, "operating margin", 10, "BETA"),
            ],
            ["ACME", "BETA"],
        ),
        BenchmarkCase(
            "business_strategy",
            ResearchRequest(question="What is ACME's manufacturing strategy?", tickers=["ACME"]),
            ResearchPlan(
                objectives=["Describe manufacturing strategy"],
                metrics=[],
                formulas=[],
                business_queries=["ACME manufacturing strategy"],
            ),
            (
                ExpectedFinding(
                    strategy_id,
                    (r"\bACME\b", "outsourc", "independent foundr"),
                    "ACME outsources manufacturing to independent foundries.",
                ),
            ),
        ),
    ]


def _company(cik: int) -> dict:
    """Build synthetic annual SEC Company Facts for a benchmark company."""
    revenues = [80, 100, 150]
    incomes = [16, 20, 30] if cik == 1 else [8, 10, 15]
    tags = {
        "Revenues": revenues,
        "OperatingIncomeLoss": incomes,
        "NetCashProvidedByUsedInOperatingActivities": [25, 36, 50],
        "PaymentsToAcquirePropertyPlantAndEquipment": [10, 12, 20],
    }
    return {
        "cik": cik,
        "facts": {
            "us-gaap": {
                tag: {
                    "units": {
                        "USD": [
                            {
                                "start": f"{year}-01-01",
                                "end": f"{year}-12-31",
                                "filed": f"{year + 1}-02-01",
                                "form": "10-K",
                                "accn": f"{cik:010d}-{(year + 1) % 100:02d}-000001",
                                "val": value,
                            }
                            for year, value in zip((2022, 2023, 2024), values, strict=True)
                        ]
                    }
                }
                for tag, values in tags.items()
            }
        },
    }


def _fixture_response(request: httpx.Request) -> httpx.Response:
    """Serve deterministic SEC and Tavily responses to benchmark HTTP requests."""
    if request.url.path == "/files/company_tickers.json":
        data = {"0": {"ticker": "ACME", "cik_str": 1}, "1": {"ticker": "BETA", "cik_str": 2}}
    elif request.url.path.startswith("/submissions/"):
        data = {
            "filings": {
                "recent": {
                    "form": ["10-K"] * 3,
                    "reportDate": [f"{y}-12-31" for y in (2024, 2023, 2022)],
                    "filingDate": [f"{y}-02-01" for y in (2025, 2024, 2023)],
                },
                "files": [],
            }
        }
    elif request.url.host == "data.sec.gov":
        data = _company(int(request.url.path.split("CIK")[1].split(".")[0]))
    elif request.url.host == "api.tavily.com":
        data = {
            "results": [
                {
                    "url": "https://example.com/acme/strategy",
                    "title": "ACME strategy statement",
                    "raw_content": "ACME outsources manufacturing to independent foundries.",
                    "score": 0.95,
                    "published_date": "2025-01-01",
                }
            ]
        }
    else:
        return httpx.Response(404)
    return httpx.Response(200, json=data)


def _scripted_completion(case: BenchmarkCase):
    """Create an offline model stub for a benchmark case."""

    def complete(**kwargs):
        """Return the requested structured model response with synthetic usage counts."""
        system = kwargs["messages"][0]["content"]
        payload = json.loads(kwargs["messages"][1]["content"])
        if '"title": "ResearchPlan"' in system:
            result = case.plan.model_dump(mode="json")
        elif '"title": "ClaimReview"' in system:
            result = {
                "verdicts": [
                    {
                        "claim_index": claim["claim_index"],
                        "supported": True,
                        "reason": "Fixture support.",
                    }
                    for claim in payload["claims"]
                ]
            }
        elif '"title": "Review"' in system:
            result = {"gaps": [], "retry_business_queries": []}
        else:
            result = {
                "title": case.name,
                "claims": [
                    {"text": finding.example, "evidence_ids": [finding.evidence_id]}
                    for finding in case.expected
                ],
                "limitations": [],
            }
        content = json.dumps(result)
        # Character-derived usage is for harness testing only.
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(
                prompt_tokens=sum(len(msg["content"]) for msg in kwargs["messages"]) // 4,
                completion_tokens=len(content) // 4,
            ),
        )

    return complete


def run_baseline(
    request: ResearchRequest,
    plan: ResearchPlan,
    provider: LiteLLMProvider,
    financial: SECResearcher,
    business: BusinessResearcher,
    budget: RunBudget,
) -> ResearchResult:
    """One reporting stage with a supplied retrieval plan and the same evidence tools."""
    facts, gaps = financial.research(
        request,
        required_metrics(plan.metrics, plan.formulas),
        plan.formulas,
        budget=budget,
    )
    evidence, business_gaps = business.research(
        plan.business_queries,
        request.as_of,
        [],
        budget=budget,
        request=request,
        sec=financial,
    )
    calculations, calc_gaps = calculate_metrics(facts, plan.formulas)
    state = {
        "request": request,
        "plan": plan,
        "facts": facts,
        "business_evidence": evidence,
        "calculations": calculations,
        "financial_gaps": gaps,
        "business_gaps": business_gaps,
        "calculation_gaps": calc_gaps,
        "planning_gaps": [],
        "review_errors": [],
    }
    draft = provider.generate(
        ReportDraft, WRITER_INSTRUCTIONS, evidence_payload(state), budget=budget
    )
    report = validate_citations(draft, state)
    return ResearchResult(
        request=request,
        plan=plan,
        facts=facts,
        business_evidence=evidence,
        calculations=calculations,
        report=report,
        trace=[],
        model_calls=budget.calls,
        limitations=list(dict.fromkeys([*known_gaps(state), *report.limitations])),
    )


def run_benchmark(settings: Settings, *, mock: bool = False) -> dict:
    """Compare the full workflow with one model call using a fixed retrieval plan."""
    cases = []
    for case in benchmark_cases():
        modes = {}
        for mode in ("workflow", "single_agent"):
            provider = LiteLLMProvider(
                settings, completion=_scripted_completion(case) if mock else None
            )
            started = time.monotonic()
            error = None
            with httpx.Client(transport=httpx.MockTransport(_fixture_response)) as client:
                financial = SECResearcher(client, "Synthetic benchmark contact@example.com")
                business = BusinessResearcher(client, "synthetic-key")
                try:
                    if mode == "workflow":
                        report = (
                            ResearchWorkflow(provider, financial, business).run(case.request).report
                        )
                    else:
                        budget = RunBudget(settings.max_run_seconds, settings.max_run_tokens)
                        report = run_baseline(
                            case.request, case.plan, provider, financial, business, budget
                        ).report
                except (ProviderError, BudgetExceeded) as exc:
                    error = str(exc)
                    report = ReportDraft(title=case.name, claims=[], limitations=[error])
            calls = provider.calls
            matched = sum(
                any(finding.matches(claim) for claim in report.claims) for finding in case.expected
            )
            modes[mode] = {
                "expected_findings": len(case.expected),
                "correct_findings": matched,
                "finding_accuracy": matched / len(case.expected),
                "claims": [claim.model_dump(mode="json") for claim in report.claims],
                "limitations": report.limitations,
                "model_calls": len(calls),
                "prompt_tokens": sum(call.prompt_tokens or 0 for call in calls)
                if all(call.prompt_tokens is not None for call in calls)
                else None,
                "completion_tokens": sum(call.completion_tokens or 0 for call in calls)
                if all(call.completion_tokens is not None for call in calls)
                else None,
                "cost_usd": sum(call.cost_usd or 0 for call in calls)
                if calls and all(call.cost_usd is not None for call in calls)
                else None,
                "latency_ms": round((time.monotonic() - started) * 1000, 2),
                "error": error,
            }
        cases.append({"name": case.name, **modes})

    summary = {}
    for mode in ("workflow", "single_agent"):
        rows = [case[mode] for case in cases]
        summary[mode] = {
            "finding_accuracy": sum(row["correct_findings"] for row in rows)
            / sum(row["expected_findings"] for row in rows),
            "mean_latency_ms": round(sum(row["latency_ms"] for row in rows) / len(rows), 2),
            "model_calls": sum(row["model_calls"] for row in rows),
            **{
                field: sum(row[field] for row in rows)
                if all(row[field] is not None for row in rows)
                else None
                for field in ("prompt_tokens", "completion_tokens", "cost_usd")
            },
        }
    return {
        "mode": "scripted_harness" if mock else "model_on_synthetic_fixtures",
        "model": settings.model,
        "baseline": "One reporting call supplied with the expected retrieval plan and same tools.",
        "summary": summary,
        "cases": cases,
    }
