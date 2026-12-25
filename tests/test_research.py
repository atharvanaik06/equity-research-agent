import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from equity_research.business import BusinessResearcher
from equity_research.calculations import calculate_metrics
from equity_research.config import Settings
from equity_research.models import Formula, Metric, ResearchPlan, ResearchRequest
from equity_research.providers import LiteLLMProvider, ProviderError
from equity_research.sec import SECResearcher, annual_facts
from equity_research.valuation import DCFInputs, discounted_cash_flow
from equity_research.workflow import ResearchWorkflow


def observation(start, end, filed, value, accession="0001045810-25-000001"):
    return {
        "start": start,
        "end": end,
        "filed": filed,
        "val": value,
        "form": "10-K",
        "accn": accession,
    }


def company_data():
    revenue = [
        observation("2023-01-01", "2023-12-31", "2024-02-01", 100),
        observation("2024-01-01", "2024-12-31", "2025-02-01", 150),
        observation("2024-01-01", "2024-12-31", "2026-02-01", 160),
        observation("2024-10-01", "2024-12-31", "2025-02-01", 45),
    ]
    income = [observation("2024-01-01", "2024-12-31", "2025-02-01", 30)]
    return {
        "cik": 1045810,
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": revenue}},
                "OperatingIncomeLoss": {"units": {"USD": income}},
            }
        },
    }


def submissions(*years):
    return {
        "filings": {
            "recent": {
                "form": ["10-K"] * len(years),
                "reportDate": [f"{year}-12-31" for year in years],
                "filingDate": [f"{year + 1}-02-01" for year in years],
            },
            "files": [],
        }
    }


def test_annual_selection_and_point_in_time_calculations():
    as_of = date(2025, 12, 31)
    revenues = annual_facts(company_data(), "NVDA", Metric.REVENUE, as_of)
    assert [fact.value for fact in revenues] == [Decimal(150), Decimal(100)]
    income = annual_facts(company_data(), "NVDA", Metric.OPERATING_INCOME, as_of)
    results, _ = calculate_metrics(
        [*revenues, *income], [Formula.REVENUE_GROWTH, Formula.OPERATING_MARGIN]
    )
    assert {item.formula: item.value for item in results} == {
        Formula.REVENUE_GROWTH: Decimal(50),
        Formula.OPERATING_MARGIN: Decimal(20),
    }
    assert all(len(item.evidence_ids) == 2 for item in results)
    assert annual_facts(company_data(), "NVDA", Metric.REVENUE, date(2026, 3, 1))[0].value == 160


def test_incompatible_periods_are_rejected():
    as_of = date(2025, 12, 31)
    revenue = annual_facts(company_data(), "NVDA", Metric.REVENUE, as_of)[0]
    income = annual_facts(company_data(), "NVDA", Metric.OPERATING_INCOME, as_of)[0]
    income = income.model_copy(update={"period_start": date(2024, 1, 2)})
    results, gaps = calculate_metrics([revenue, income], [Formula.OPERATING_MARGIN])
    assert not results
    assert "incompatible" in gaps[0]


def reply(content):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(prompt_tokens=11, completion_tokens=12),
    )


@pytest.mark.parametrize(
    "model",
    [
        "openai/gpt-6-luna",
        "anthropic/claude-sonnet-4-5",
        "ollama/llama3.2",
        "gemini/gemini-2.5-flash",
    ],
)
def test_model_switching_and_schema_validation(model):
    def complete(**kwargs):
        assert kwargs["model"] == model
        return reply('{"objectives":["growth"],"metrics":[],"formulas":[],"business_queries":[]}')

    provider = LiteLLMProvider(Settings(model=model), completion=complete)
    assert provider.generate(ResearchPlan, "plan", {}).objectives == ["growth"]
    assert provider.calls[0].prompt_tokens == 11


def test_provider_rejects_malformed_output():
    provider = LiteLLMProvider(Settings(), completion=lambda **kwargs: reply("invalid"))
    with pytest.raises(ProviderError, match="valid ResearchPlan"):
        provider.generate(ResearchPlan, "plan", {})
    assert len(provider.calls) == 2


def test_end_to_end_graph_review_retry_and_citations():
    responses = iter(
        [
            (
                '{"objectives":["growth", "strategy"],"metrics":[],"formulas":["revenue_growth"],'
                '"business_queries":["NVDA strategy"]}'
            ),
            '{"gaps":["strategy incomplete"],"retry_business_queries":["NVDA customer strategy"]}',
            (
                '{"title":"Research","claims":[{"text":"Growth was 50%",'
                '"evidence_ids":["C-NVDA-revenue_growth-2024-12-31"]},'
                '{"text":"Invented claim","evidence_ids":["unknown"]},'
                '{"text":"Growth was 9999%","evidence_ids":["C-NVDA-revenue_growth-2024-12-31"]},'
                '{"text":"NVDA owns every competitor",'
                '"evidence_ids":["C-NVDA-revenue_growth-2024-12-31"]}],"limitations":[]}'
            ),
            (
                '{"verdicts":[{"claim_index":0,"supported":true,"reason":"Growth is 50%"},'
                '{"claim_index":1,"supported":false,"reason":"No ownership evidence"}]}'
            ),
            (
                '{"replacements":[{"issue_index":0,"claim":{"text":"Invented claim",'
                '"evidence_ids":["unknown"]}},'
                '{"issue_index":1,"claim":{"text":"NVDA revenue growth was 50% in 2024",'
                '"evidence_ids":["C-NVDA-revenue_growth-2024-12-31"]}},'
                '{"issue_index":2,"claim":{"text":"NVDA owns every competitor",'
                '"evidence_ids":["C-NVDA-revenue_growth-2024-12-31"]}}]}'
            ),
            (
                '{"verdicts":[{"claim_index":0,"supported":true,"reason":"Correct annual growth"},'
                '{"claim_index":1,"supported":false,"reason":"No ownership evidence"}]}'
            ),
        ]
    )
    provider = LiteLLMProvider(Settings(), completion=lambda **kwargs: reply(next(responses)))
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json={"0": {"ticker": "NVDA", "cik_str": 1045810}})
        if request.url.path.startswith("/submissions/"):
            return httpx.Response(200, json=submissions(2024, 2023))
        if request.url.host == "data.sec.gov":
            data = company_data()
            # Keep this fixture independent of the real test execution date.
            data["facts"]["us-gaap"]["Revenues"]["units"]["USD"].pop(2)
            return httpx.Response(200, json=data)
        assert request.url.host == "api.tavily.com"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://example.com/source",
                        "title": "Strategy",
                        "raw_content": "Evidence",
                    }
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        workflow = ResearchWorkflow(
            provider,
            SECResearcher(client, "test contact@example.com"),
            BusinessResearcher(client, "test-key"),
        )
        result = workflow.run(
            ResearchRequest(
                question="Analyze growth and strategy", tickers=["NVDA"], annual_periods=2
            )
        )
    assert len(requests) == 5
    assert len(result.business_evidence) == 1
    assert len(result.report.claims) == 2
    assert result.calculations[0].value == 50
    assert [trace.step for trace in result.trace].count("supervisor") == 1
    assert [call.schema_name for call in result.model_calls] == [
        "ResearchPlan",
        "Review",
        "ReportDraft",
        "ClaimReview",
        "ClaimRepair",
        "ClaimReview",
    ]
    assert [trace.step for trace in result.trace].count("quantitative_analyst") == 1
    assert result.report.claims[0].text == "Growth was 50%"
    assert "unknown evidence references" in " ".join(result.limitations)
    assert result.report.claims[1].text == "NVDA revenue growth was 50% in 2024"
    assert "unsupported numerical values" not in " ".join(result.limitations)
    assert "without adequate support" in " ".join(result.limitations)


def test_sec_resolves_new_tickers_and_reports_unknown_symbols():
    def handle(request):
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json={"0": {"ticker": "AAPL", "cik_str": 320193}})
        if request.url.path.startswith("/submissions/"):
            return httpx.Response(200, json=submissions(2024, 2023))
        assert request.url.path.endswith("CIK0000320193.json")
        data = {**company_data(), "cik": 320193}
        return httpx.Response(200, json=data)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        facts, gaps = SECResearcher(client, "test contact@example.com").research(
            ResearchRequest(
                question="Compare revenue",
                tickers=["AAPL", "UNKNOWN"],
                annual_periods=2,
                as_of=date(2025, 12, 31),
            ),
            [Metric.REVENUE],
        )
    assert len(facts) == 2
    assert all(fact.ticker == "AAPL" and "/data/320193/" in fact.source_url for fact in facts)
    assert len(gaps) == 1 and "UNKNOWN" in gaps[0]


def test_dcf_and_invalid_growth():
    inputs = DCFInputs(
        annual_free_cash_flows=[100, 110],
        discount_rate=0.1,
        terminal_growth=0,
        net_debt=20,
        shares_outstanding=10,
    )
    valuation = discounted_cash_flow(inputs)
    expected = (100 / 1.1 + 110 / 1.1**2 + 1100 / 1.1**2 - 20) / 10
    assert valuation.implied_value_per_share == pytest.approx(expected)
    with pytest.raises(ValueError, match="Discount rate must exceed"):
        DCFInputs(
            annual_free_cash_flows=[100],
            discount_rate=0.1,
            terminal_growth=0.1,
            net_debt=0,
            shares_outstanding=10,
        )


def test_fiscal_calendar_and_growth_baseline_are_selected_independently_of_revenue():
    data = company_data()
    gaap = data["facts"]["us-gaap"]
    gaap["Revenues"]["units"]["USD"].append(
        observation("2022-01-01", "2022-12-31", "2023-02-01", 80)
    )
    gaap["OperatingIncomeLoss"]["units"]["USD"].append(
        observation("2025-01-01", "2025-12-31", "2026-02-01", 50)
    )
    requests = []

    def handle(request):
        requests.append(request.url.path)
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json={"0": {"ticker": "NVDA", "cik_str": 1045810}})
        if request.url.path.startswith("/submissions/"):
            return httpx.Response(200, json=submissions(2025, 2024, 2023, 2022))
        return httpx.Response(200, json=data)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        researcher = SECResearcher(client, "test contact@example.com")
        request = ResearchRequest(
            question="Operating income",
            tickers=["NVDA"],
            annual_periods=2,
            as_of=date(2026, 3, 1),
        )
        facts, gaps = researcher.research(request, [Metric.OPERATING_INCOME])
        assert not gaps
        assert {fact.period_end.year for fact in facts} == {2024, 2025}
        request = request.model_copy(update={"as_of": date(2025, 12, 31)})
        facts, gaps = researcher.research(request, [Metric.REVENUE], [Formula.REVENUE_GROWTH])
        assert len(requests) == 3  # Directory, facts and fiscal calendar are cached.
    assert not gaps
    assert [fact.period_end.year for fact in facts if fact.comparison_only] == [2022]
    calculations, gaps = calculate_metrics(facts, [Formula.REVENUE_GROWTH])
    assert not gaps
    assert {item.period_end.year: item.value for item in calculations} == {
        2023: Decimal(25),
        2024: Decimal(50),
    }


def test_conflicting_observations_and_mixed_filings_are_rejected():
    data = company_data()
    revenues = data["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    revenues.append(observation("2024-01-01", "2024-12-31", "2025-02-01", 999))
    cutoff = date(2025, 12, 31)
    assert [fact.value for fact in annual_facts(data, "NVDA", Metric.REVENUE, cutoff)] == [100]
    revenues.reverse()
    assert [fact.value for fact in annual_facts(data, "NVDA", Metric.REVENUE, cutoff)] == [100]
    data = company_data()
    as_of = date(2026, 3, 1)
    facts = [
        *annual_facts(data, "NVDA", Metric.REVENUE, as_of),
        *annual_facts(data, "NVDA", Metric.OPERATING_INCOME, as_of),
    ]
    calculations, gaps = calculate_metrics(facts, [Formula.OPERATING_MARGIN])
    assert not calculations
    assert any("mixed filings" in gap for gap in gaps)


def test_business_research_uses_relevant_passages_and_snippet_fallback():
    def handle(request):
        return httpx.Response(
            200,
            json={
                "results": [
                    {"url": "https://[broken", "raw_content": "invalid"},
                    {
                        "url": "https://example.com/relevant?utm_source=a",
                        "raw_content": "menu " * 3000
                        + "ACME outsources semiconductor manufacturing.",
                        "score": 0.95,
                        "published_date": "2025-01-01",
                    },
                    {
                        "url": "https://example.com/snippet",
                        "raw_content": None,
                        "content": "ACME manufacturing strategy",
                        "score": 0.8,
                    },
                    {
                        "url": "https://example.com/relevant#section",
                        "raw_content": "ACME outsources semiconductor manufacturing.",
                        "score": 0.7,
                    },
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        evidence, gaps = BusinessResearcher(client, "test-key").research(
            ["ACME manufacturing", " acme  MANUFACTURING "], date.today(), []
        )
    assert not gaps
    assert len(evidence) == 2
    assert "outsources semiconductor manufacturing" in evidence[0].excerpt
    assert len(evidence[0].excerpt) <= 1800
    assert evidence[0].published_at == date(2025, 1, 1)
    assert evidence[1].excerpt_kind == "search_snippet"


def test_direct_annual_report_cutoff_and_passage_cache():
    requests = []
    correct = "0001045810-25-000002"
    newer = "0001045810-26-000003"

    def handle(request):
        requests.append(str(request.url))
        assert request.headers["User-Agent"] == "test contact@example.com"
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(
                200, json={"0": {"ticker": "NVDA", "cik_str": 1045810, "title": "NVIDIA CORP"}}
            )
        if request.url.path.startswith("/submissions/"):
            return httpx.Response(
                200,
                json={
                    "name": "NVIDIA CORPORATION",
                    "filings": {
                        "recent": {
                            "form": ["10-K", "10-K/A", "10-K"],
                            "reportDate": ["2026-01-25", "2025-01-26", "2025-01-26"],
                            "filingDate": ["2026-02-24", "2025-04-02", "2025-02-26"],
                            "accessionNumber": [newer, "0001045810-25-000010", correct],
                            "primaryDocument": [
                                "nvda-20260125.htm",
                                "amendment.htm",
                                "nvda-20250126.htm",
                            ],
                        },
                        "files": [],
                    },
                },
            )
        assert request.url.path.endswith(f"/{correct.replace('-', '')}/nvda-20250126.htm")
        html = (
            "<html><script>manufacturing hidden script</script>"
            "<ix:header><ix:hidden>manufacturing hidden xbrl</ix:hidden></ix:header>"
            + "<div>navigation</div>"
            * 200
            + "<p>NVIDIA outsources wafer fabrication to independent foundries. "
            "The semiconductor manufacturing strategy depends on suppliers.</p></html>"
        )
        return httpx.Response(200, text=html)

    request = ResearchRequest(
        question="Explain NVIDIA manufacturing in the Form 10-K for the year ended January 26, 2025.",
        tickers=["NVDA"],
        as_of=date(2025, 3, 1),
    )
    query = "NVIDIA FY2025 Form 10-K manufacturing suppliers"
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        sec = SECResearcher(client, "test contact@example.com")
        business = BusinessResearcher(client, None)
        evidence, gaps = business.research([query], request.as_of, [], request=request, sec=sec)
        assert not gaps
        assert len(evidence) == 1
        item = evidence[0]
        assert item.excerpt_kind == "sec_filing_passage"
        assert item.filing_accession == correct
        assert item.filing_period_end == date(2025, 1, 26)
        assert item.published_at == date(2025, 2, 26)
        assert "outsources wafer fabrication" in item.excerpt
        assert "hidden script" not in item.excerpt
        assert "hidden xbrl" not in item.excerpt
        refined, gaps = business.research(
            [query + " foundries"], request.as_of, evidence, request=request, sec=sec
        )
        assert not gaps and len(refined) == 1
        assert len(refined[0].queries) == 2
        # Ordinary graph entrypoint must retrieve the original filing even if
        # the planner omitted the filing-specific business query.
        responses = iter(
            [
                {
                    "objectives": ["manufacturing"],
                    "metrics": [],
                    "formulas": [],
                    "business_queries": [],
                },
                {"gaps": [], "retry_business_queries": []},
                {
                    "title": "Research",
                    "claims": [
                        {
                            "text": "NVIDIA outsources wafer fabrication to independent foundries.",
                            "evidence_ids": [item.id],
                        }
                    ],
                    "limitations": [],
                },
                {
                    "verdicts": [
                        {"claim_index": 0, "supported": True, "reason": "Supported by filing."}
                    ]
                },
            ]
        )
        provider = LiteLLMProvider(
            Settings(), completion=lambda **kwargs: reply(json.dumps(next(responses)))
        )
        result = ResearchWorkflow(provider, sec, business).run(request)
        assert result.plan.business_queries
        assert result.business_evidence[0].filing_accession == correct
        assert len(result.report.claims) == 1
        assert [call.schema_name for call in result.model_calls].count("Review") == 1
    assert len(requests) == 3


def test_direct_filing_unavailable_falls_back_to_live_search():
    def handle(request):
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json={"0": {"ticker": "NVDA", "cik_str": 1045810}})
        if request.url.path.startswith("/submissions/"):
            return httpx.Response(200, json=submissions(2024))
        assert request.url.host == "api.tavily.com"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://example.com/nvda",
                        "raw_content": "NVIDIA outsources wafer fabrication.",
                    }
                ]
            },
        )

    request = ResearchRequest(
        question="Explain NVIDIA's FY2024 10-K manufacturing strategy.",
        tickers=["NVDA"],
    )
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        evidence, gaps = BusinessResearcher(client, "test-key").research(
            ["NVIDIA FY2024 10-K manufacturing"],
            request.as_of,
            [],
            request=request,
            sec=SECResearcher(client, "test contact@example.com"),
        )
    assert len(evidence) == 1 and evidence[0].excerpt_kind == "page_passage"
    assert any("no eligible original annual report" in gap for gap in gaps)


def test_malformed_search_response_becomes_a_limitation():
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"results": None}))
    ) as client:
        evidence, gaps = BusinessResearcher(client, "test-key").research(
            ["strategy"], date.today(), []
        )
    assert not evidence
    assert "Business search failed" in gaps[0]


def test_transient_data_request_is_retried(monkeypatch):
    from equity_research.runtime import fetch_json

    monkeypatch.setattr("equity_research.runtime.time.sleep", lambda _: None)
    statuses = iter([503, 200])
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(next(statuses), json={"ok": True}))
    ) as client:
        assert fetch_json(client, "GET", "https://example.com") == {"ok": True}


def test_model_retry_and_token_budget():
    from equity_research.runtime import BudgetExceeded, RunBudget

    content = iter(
        ["invalid", '{"objectives":["growth"],"metrics":[],"formulas":[],"business_queries":[]}']
    )
    provider = LiteLLMProvider(Settings(), completion=lambda **kwargs: reply(next(content)))
    assert provider.generate(ResearchPlan, "plan", {}).objectives == ["growth"]
    assert len(provider.calls) == 2
    assert provider.calls[0].error and provider.calls[1].error is None
    with pytest.raises(BudgetExceeded, match="token budget"):
        provider.generate(ResearchPlan, "plan", {}, budget=RunBudget(10, 1))
    assert len(provider.calls) == 2


def test_supervisor_can_add_financial_formulas_without_reloading_cached_data():
    responses = iter(
        [
            '{"objectives":["performance"],"metrics":["revenue"],"formulas":[],"business_queries":[]}',
            '{"gaps":["margin missing"],"retry_business_queries":[],"additional_formulas":["operating_margin"]}',
            (
                '{"title":"Research","claims":[{"text":"NVDA operating margin was 20% in 2024",'
                '"evidence_ids":["C-NVDA-operating_margin-2024-12-31"]}],"limitations":[]}'
            ),
            '{"verdicts":[{"claim_index":0,"supported":true,"reason":"Margin is 20%"}]}',
        ]
    )
    provider = LiteLLMProvider(Settings(), completion=lambda **kwargs: reply(next(responses)))
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json={"0": {"ticker": "NVDA", "cik_str": 1045810}})
        if request.url.path.startswith("/submissions/"):
            return httpx.Response(200, json=submissions(2024, 2023))
        return httpx.Response(200, json=company_data())

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = ResearchWorkflow(
            provider,
            SECResearcher(client, "test contact@example.com"),
            BusinessResearcher(client, None),
        ).run(
            ResearchRequest(
                question="Analyze performance",
                tickers=["NVDA"],
                annual_periods=2,
                as_of=date(2025, 12, 31),
            )
        )
    assert len(requests) == 3
    assert result.calculations[0].value == 20
    assert len(result.report.claims) == 1
    assert [trace.step for trace in result.trace].count("financial_researcher") == 2
    assert [call.schema_name for call in result.model_calls] == [
        "ResearchPlan",
        "Review",
        "ReportDraft",
        "ClaimReview",
    ]


def test_financial_and_business_branches_run_concurrently():
    from threading import Barrier

    barrier = Barrier(2, timeout=3)
    responses = iter(
        [
            '{"objectives":["performance"],"metrics":["revenue"],"formulas":[],"business_queries":["NVDA"]}',
            '{"gaps":[],"retry_business_queries":[]}',
            '{"title":"Research","claims":[],"limitations":[]}',
        ]
    )
    provider = LiteLLMProvider(Settings(), completion=lambda **kwargs: reply(next(responses)))

    def handle(request):
        if request.url.path == "/files/company_tickers.json":
            barrier.wait()
            return httpx.Response(200, json={"0": {"ticker": "NVDA", "cik_str": 1045810}})
        if request.url.host == "api.tavily.com":
            barrier.wait()
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "url": "https://example.com",
                            "raw_content": "NVDA evidence",
                        }
                    ]
                },
            )
        if request.url.path.startswith("/submissions/"):
            return httpx.Response(200, json=submissions(2024, 2023))
        return httpx.Response(200, json=company_data())

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = ResearchWorkflow(
            provider,
            SECResearcher(client, "test contact@example.com"),
            BusinessResearcher(client, "key"),
        ).run(ResearchRequest(question="Analyze performance", tickers=["NVDA"], annual_periods=2))
    assert result.facts and result.business_evidence


def test_dcf_rejects_non_finite_outputs():
    inputs = DCFInputs(
        annual_free_cash_flows=[1e308],
        discount_rate=0.01,
        terminal_growth=0,
        net_debt=0,
        shares_outstanding=1,
    )
    with pytest.raises(ValueError):
        discounted_cash_flow(inputs)


def test_benchmark_scripted_harness():
    from equity_research.benchmark import run_benchmark

    result = run_benchmark(Settings(), mock=True)
    assert result["mode"] == "scripted_harness"
    assert result["summary"]["workflow"]["finding_accuracy"] == 1
    assert result["summary"]["single_agent"]["finding_accuracy"] == 1
    assert (
        result["summary"]["workflow"]["model_calls"]
        > result["summary"]["single_agent"]["model_calls"]
    )
    assert result["summary"]["workflow"]["cost_usd"] is None


def test_numeric_claims_bind_single_metric_and_period():
    from equity_research.claims import validate_citations
    from equity_research.models import ReportClaim, ReportDraft

    data = company_data()
    data["facts"]["us-gaap"]["Revenues"]["units"]["USD"].append(
        observation("2022-01-01", "2022-12-31", "2023-02-01", 80)
    )
    facts = [
        *annual_facts(data, "NVDA", Metric.REVENUE, date(2025, 12, 31)),
        *annual_facts(data, "NVDA", Metric.OPERATING_INCOME, date(2025, 12, 31)),
    ]
    calculations, _ = calculate_metrics(facts, [Formula.REVENUE_GROWTH, Formula.OPERATING_MARGIN])
    ids = [item.id for item in calculations]
    draft = ReportDraft(
        title="Research",
        limitations=[],
        claims=[
            ReportClaim(text="NVDA revenue growth was 50% for 2024-12-31", evidence_ids=ids),
            ReportClaim(text="NVDA revenue growth was 25% for 2024-12-31", evidence_ids=ids),
            ReportClaim(text="NVDA operating margin was 50% for 2024-12-31", evidence_ids=ids),
        ],
    )
    report = validate_citations(
        draft,
        {
            "facts": facts,
            "calculations": calculations,
            "business_evidence": [],
        },
    )
    assert len(report.claims) == 1
    assert report.claims[0].text == draft.claims[0].text


def test_comparison_data_available_before_first_annual_filing_is_retained():
    data = company_data()
    data["facts"]["us-gaap"]["Revenues"]["units"]["USD"].append(
        observation("2022-01-01", "2022-12-31", "2025-02-01", 80)
    )

    def handle(request):
        if request.url.path == "/files/company_tickers.json":
            return httpx.Response(200, json={"0": {"ticker": "NVDA", "cik_str": 1045810}})
        if request.url.path.startswith("/submissions/"):
            return httpx.Response(200, json=submissions(2024))
        return httpx.Response(200, json=data)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        facts, gaps = SECResearcher(client, "test contact@example.com").research(
            ResearchRequest(
                question="Annual growth",
                tickers=["NVDA"],
                annual_periods=2,
                as_of=date(2025, 12, 31),
            ),
            [Metric.REVENUE],
            [Formula.REVENUE_GROWTH],
        )
    calculations, calculation_gaps = calculate_metrics(facts, [Formula.REVENUE_GROWTH])
    assert not calculation_gaps
    assert {item.period_end.year for item in calculations} == {2023, 2024}
    assert any("inferred" in gap for gap in gaps)
