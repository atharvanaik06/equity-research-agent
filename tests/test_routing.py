import json
from datetime import date

import httpx
import pytest
from test_research import reply

from equity_research.benchmark import _fixture_response
from equity_research.business import BusinessResearcher
from equity_research.config import Settings
from equity_research.models import ResearchRequest
from equity_research.providers import LiteLLMProvider
from equity_research.routing import choose_route
from equity_research.sec import SECResearcher
from equity_research.workflow import ResearchWorkflow


@pytest.fixture(autouse=True)
def offline_tracing(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "false")


def request(question, tickers=None):
    return ResearchRequest(
        question=question,
        tickers=tickers or ["ACME"],
        as_of=date(2025, 12, 31),
        annual_periods=2,
    )


@pytest.mark.parametrize(
    "question",
    [
        "Calculate ACME revenue growth for 2024.",
        "Report ACME's net income for the year ended December 31, 2024.",
        "Compare ACME and BETA's GAAP operating margin for 2024. Which is higher?",
    ],
)
def test_explicit_financial_requests_start_single_call(question):
    route, plan = choose_route(request(question))
    assert route.initial_route == route.final_route == "single_call"
    assert plan is not None and not plan.business_queries


@pytest.mark.parametrize(
    "question",
    [
        "Explain the reasons for ACME's revenue growth.",
        "Analyze ACME's financial health.",
        "Calculate ACME's quarterly operating margin.",
        "What is ACME's adjusted operating margin?",
        "Estimate ACME's stock price.",
        "Calculate ACME's revenue and EBITDA.",
        "Calculate revenue available as of February 1, 2025.",
        "Calculate ACME revenue for the previous fiscal year.",
        "Calculate ACME's percentage increase in operating income.",
        "How much did ACME's operating margin increase?",
        "Report ACME revenue for 2021-2024.",
    ],
)
def test_complex_or_unsupported_questions_start_multi_agent(question):
    route, plan = choose_route(request(question))
    assert route.initial_route == route.final_route == "multi_agent"
    assert plan is None


def test_excel_and_explicit_full_workflow_route_multi_agent():
    task = request("Calculate ACME's revenue.")
    assert choose_route(task, excel=True)[0].initial_route == "multi_agent"
    assert choose_route(task, architecture="workflow")[0].initial_route == "multi_agent"


def test_hybrid_fast_financial_comparison_uses_one_call():
    ids = ["C-ACME-operating_margin-2024-12-31", "C-BETA-operating_margin-2024-12-31"]
    task = request(
        "Compare ACME and BETA's operating margin for 2024. Which is higher?",
        ["ACME", "BETA"],
    )

    def complete(**kwargs):
        assert '"title": "FinancialAnswerSelection"' in kwargs["messages"][0]["content"]
        payload = json.loads(kwargs["messages"][1]["content"])
        assert payload["plan"]["formulas"] == ["operating_margin"]
        return reply(json.dumps({"evidence_ids": ids, "comparisons": [{"evidence_ids": ids}]}))

    provider = LiteLLMProvider(Settings(), completion=complete)
    with httpx.Client(transport=httpx.MockTransport(_fixture_response)) as client:
        result = ResearchWorkflow(
            provider,
            SECResearcher(client, "Test contact@example.com"),
            BusinessResearcher(client, None),
        ).run(task, architecture="hybrid")
    assert result.routing.final_route == "single_call"
    assert [call.schema_name for call in result.model_calls] == ["FinancialAnswerSelection"]
    assert len(result.report.claims) == 3
    assert "ACME had the highest operating margin" in result.report.claims[2].text
    assert not result.limitations or all("removed" not in gap for gap in result.limitations)


def test_hybrid_missing_evidence_replans_instead_of_claiming_coverage():
    task = request("Calculate ACME gross margin for 2024.")
    calls = []

    def complete(**kwargs):
        system = kwargs["messages"][0]["content"]
        payload = json.loads(kwargs["messages"][1]["content"])
        if '"title": "ResearchPlan"' in system:
            assert payload["initial_financial_plan"]["formulas"] == ["gross_margin"]
            calls.append("planner")
            return reply(
                json.dumps(
                    {
                        "objectives": [task.question],
                        "metrics": [],
                        "formulas": ["gross_margin"],
                        "business_queries": [],
                    }
                )
            )
        if '"title": "Review"' in system:
            calls.append("review")
            return reply('{"gaps":[],"retry_business_queries":[]}')
        assert '"title": "ReportDraft"' in system
        calls.append("writer")
        return reply(
            '{"title":"Research","claims":[],"limitations":["Gross profit is unavailable."]}'
        )

    provider = LiteLLMProvider(Settings(), completion=complete)
    with httpx.Client(transport=httpx.MockTransport(_fixture_response)) as client:
        result = ResearchWorkflow(
            provider,
            SECResearcher(client, "Test contact@example.com"),
            BusinessResearcher(client, None),
        ).run(task, architecture="hybrid")
    assert result.routing.initial_route == "single_call"
    assert result.routing.final_route == "multi_agent"
    assert result.routing.escalation_reason
    assert calls == ["planner", "review", "writer"]
    assert not result.calculations
    assert any("gross profit" in gap.lower() for gap in result.limitations)


def test_hybrid_invalid_fast_selection_reuses_data_and_verifies_full_report():
    task = request("Calculate ACME revenue growth for 2024.")
    identifier = "C-ACME-revenue_growth-2024-12-31"
    requests = []

    def handle(http_request):
        requests.append(str(http_request.url))
        return _fixture_response(http_request)

    def complete(**kwargs):
        system = kwargs["messages"][0]["content"]
        if '"title": "FinancialAnswerSelection"' in system:
            return reply('{"evidence_ids":["unknown"],"comparisons":[]}')
        if '"title": "ReportDraft"' in system:
            return reply(
                json.dumps(
                    {
                        "title": "Research",
                        "limitations": [],
                        "claims": [
                            {
                                "text": "ACME revenue growth was 50% for 2024-12-31.",
                                "evidence_ids": [identifier],
                            }
                        ],
                    }
                )
            )
        assert '"title": "ClaimReview"' in system
        return reply('{"verdicts":[{"claim_index":0,"supported":true,"reason":"Correct."}]}')

    provider = LiteLLMProvider(Settings(), completion=complete)
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = ResearchWorkflow(
            provider,
            SECResearcher(client, "Test contact@example.com"),
            BusinessResearcher(client, None),
        ).run(task, architecture="hybrid")
    assert result.routing.final_route == "multi_agent"
    assert "required company and period rows" in result.routing.escalation_reason
    assert [call.schema_name for call in result.model_calls] == [
        "FinancialAnswerSelection",
        "ReportDraft",
        "ClaimReview",
    ]
    assert len(requests) == 3
    assert result.calculations and result.report.claims


def test_hybrid_unknown_extra_objective_escalates_before_single_call():
    task = request("Report ACME revenue for 2024 and identify its headquarters.")

    def complete(**kwargs):
        system = kwargs["messages"][0]["content"]
        assert '"title": "FinancialAnswerSelection"' not in system
        if '"title": "ResearchPlan"' in system:
            return reply(
                '{"objectives":["Revenue and location"],"metrics":["revenue"],'
                '"formulas":[],"business_queries":[]}'
            )
        if '"title": "Review"' in system:
            return reply('{"gaps":[],"retry_business_queries":[]}')
        if '"title": "ClaimReview"' in system:
            return reply('{"verdicts":[{"claim_index":0,"supported":true,"reason":"Correct."}]}')
        return reply(
            '{"title":"Research","claims":[{"text":"ACME revenue was $150 for 2024-12-31.",'
            '"evidence_ids":["F-ACME-revenue-2024-12-31"]}],'
            '"limitations":["Headquarters evidence is unavailable."]}'
        )

    provider = LiteLLMProvider(Settings(), completion=complete)
    with httpx.Client(transport=httpx.MockTransport(_fixture_response)) as client:
        result = ResearchWorkflow(
            provider,
            SECResearcher(client, "Test contact@example.com"),
            BusinessResearcher(client, None),
        ).run(task, architecture="hybrid")
    assert result.routing.initial_route == "single_call"
    assert result.routing.final_route == "multi_agent"
    assert result.plan.metrics
    assert not result.plan.formulas
