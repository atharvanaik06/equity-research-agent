import copy
import json
from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import httpx
import pytest

from equity_research.benchmark import _fixture_response, _scripted_completion, benchmark_cases
from equity_research.business import BusinessResearcher
from equity_research.config import Settings
from equity_research.models import ChartSpec, Formula
from equity_research.providers import LiteLLMProvider
from equity_research.sec import SECResearcher
from equity_research.tracing import ResearchTrace
from equity_research.workflow import ResearchWorkflow


class RecordingClient:
    """Record the SDK's actual RunTree create/update calls without a hosted account."""

    def __init__(self):
        self.created = []
        self.updated = []
        self.flushed = False

    def create_run(self, **kwargs):
        self.created.append(copy.deepcopy(kwargs))

    def update_run(self, run_id, **kwargs):
        self.updated.append({"id": run_id, **copy.deepcopy(kwargs)})

    def flush(self, timeout=None):
        self.flushed = True


def _recording_trace(monkeypatch):
    client = RecordingClient()
    tracer = ResearchTrace(client, "test-equity-research")
    monkeypatch.setattr(ResearchTrace, "from_environment", classmethod(lambda cls: tracer))
    return client


def _assert_one_trace(client, result):
    roots = [run for run in client.created if not run.get("parent_run_id")]
    assert len(roots) == 1
    root = roots[0]
    assert root["name"] == "equity_research"
    assert result.langsmith_trace_id == str(root["id"])
    assert {run["trace_id"] for run in client.created} == {root["id"]}
    assert {run["id"] for run in client.created} == {run["id"] for run in client.updated}
    assert client.flushed
    return {run["id"]: run for run in client.created}


def test_trace_captures_nested_model_and_parallel_tool_attempts(monkeypatch):
    secret = "private-test-credential-not-for-traces"
    monkeypatch.setenv("TEST_API_KEY", secret)
    client = _recording_trace(monkeypatch)
    case = benchmark_cases()[0]
    request = case.request.model_copy(
        update={
            "as_of": date.today(),
            "question": f"Compare growth and strategy {secret}",
        }
    )
    case = replace(
        case,
        request=request,
        plan=case.plan.model_copy(
            update={
                "business_queries": ["ACME manufacturing strategy", "ACME supply chain"],
            }
        ),
    )
    scripted = _scripted_completion(case)
    model_attempts = 0

    def completion(**kwargs):
        nonlocal model_attempts
        model_attempts += 1
        if model_attempts == 1:
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="malformed output"))],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2),
            )
        return scripted(**kwargs)

    failed = False

    def response(request):
        nonlocal failed
        if "/companyfacts/" in request.url.path and not failed:
            failed = True
            return httpx.Response(503, json={"error": "temporary failure"})
        return _fixture_response(request)

    provider = LiteLLMProvider(Settings(), completion=completion)
    with httpx.Client(transport=httpx.MockTransport(response)) as http:
        result = ResearchWorkflow(
            provider,
            SECResearcher(http, "test contact@example.com"),
            BusinessResearcher(http, "tavily-credential-not-for-traces"),
        ).run(request)

    assert len(result.report.claims) == 2
    assert not result.tracing_warnings, result.tracing_warnings
    indexed = _assert_one_trace(client, result)
    updates = {run["id"]: run for run in client.updated}

    planner_attempts = [run for run in client.created if run["name"] == "ResearchPlan"]
    assert len(planner_attempts) == 2
    assert planner_attempts[0]["inputs"]["messages"][0]["role"] == "system"
    assert updates[planner_attempts[0]["id"]]["error"]
    assert (
        updates[planner_attempts[0]["id"]]["outputs"]["choices"][0]["message"]["content"]
        == "malformed output"
    )
    assert updates[planner_attempts[1]["id"]]["outputs"]["schema_valid"]
    assert indexed[planner_attempts[0]["parent_run_id"]]["name"] == "planner"
    assert updates[planner_attempts[0]["id"]]["outputs"]["usage_metadata"]["input_tokens"] == 10

    sec_calls = [run for run in client.created if run["name"] == "SEC request"]
    assert len(sec_calls) == 4
    assert all(indexed[run["parent_run_id"]]["name"] == "financial_researcher" for run in sec_calls)
    assert any(
        updates[run["id"]]["outputs"]["status_code"] == 503 and updates[run["id"]]["error"]
        for run in sec_calls
    )
    tavily_calls = [run for run in client.created if run["name"] == "Tavily search"]
    assert len(tavily_calls) == 2
    assert all(
        indexed[run["parent_run_id"]]["name"] == "business_researcher" for run in tavily_calls
    )
    assert {run["inputs"]["request_json"]["query"] for run in tavily_calls} == {
        "ACME manufacturing strategy",
        "ACME supply chain",
    }
    assert any("state_updates" in run.get("outputs", {}) for run in client.updated)
    trace_json = json.dumps([client.created, client.updated], default=str)
    assert secret not in trace_json
    assert "tavily-credential-not-for-traces" not in trace_json
    assert "test contact@example.com" not in trace_json
    assert "[REDACTED]" in trace_json


def test_excel_mcp_tools_are_nested_in_exporter(monkeypatch, tmp_path):
    pytest.importorskip("excel_mcp")
    client = _recording_trace(monkeypatch)
    case = benchmark_cases()[0]
    case = replace(
        case,
        plan=case.plan.model_copy(
            update={
                "charts": [ChartSpec(concept=Formula.REVENUE_GROWTH, chart_type="line")],
            }
        ),
    )
    provider = LiteLLMProvider(Settings(), completion=_scripted_completion(case))
    with httpx.Client(transport=httpx.MockTransport(_fixture_response)) as http:
        result = ResearchWorkflow(
            provider,
            SECResearcher(http, "test contact@example.com"),
            BusinessResearcher(http, None),
        ).run(case.request, excel_output=tmp_path / "growth.xlsx")
    assert result.excel_artifact, result.limitations
    indexed = _assert_one_trace(client, result)
    excel_calls = [run for run in client.created if run["name"].startswith("Excel MCP")]
    names = {run["name"] for run in excel_calls}
    assert {
        "Excel MCP initialize",
        "Excel MCP: create_workbook",
        "Excel MCP: write_range",
        "Excel MCP: create_chart",
        "Excel MCP: describe_sheet",
        "Excel MCP: read_range",
    } <= names
    assert all(indexed[run["parent_run_id"]]["name"] == "excel_exporter" for run in excel_calls)


def test_tracing_disabled_and_missing_credentials(monkeypatch):
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    tracer = ResearchTrace.from_environment()
    assert tracer.client is None
    assert not tracer.warnings
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    tracer = ResearchTrace.from_environment()
    assert tracer.client is None
    assert "LANGSMITH_API_KEY" in tracer.warnings[0]


def test_observability_failure_does_not_stop_research(monkeypatch):
    class UnavailableClient(RecordingClient):
        def create_run(self, **kwargs):
            raise ConnectionError("unavailable tracing service")

    tracer = ResearchTrace(UnavailableClient())
    monkeypatch.setattr(ResearchTrace, "from_environment", classmethod(lambda cls: tracer))
    case = benchmark_cases()[0]
    provider = LiteLLMProvider(Settings(), completion=_scripted_completion(case))
    with httpx.Client(transport=httpx.MockTransport(_fixture_response)) as http:
        result = ResearchWorkflow(
            provider,
            SECResearcher(http, "test contact@example.com"),
            BusinessResearcher(http, None),
        ).run(case.request)
    assert result.report.claims and result.calculations
    assert result.langsmith_trace_id is None
    assert "span creation failed" in result.tracing_warnings[0]


def test_trace_masks_inline_credentials_in_payloads_and_urls():
    trace = ResearchTrace()
    fields = trace.redact(
        {
            "message": '{"api_key":"sample-credential","token":"secondary-value"}',
            "url": "https://example.org/?access_token=temporary-value&limit=1",
            "x-api-key": "header-value",
        }
    )
    assert json.loads(fields["message"]) == {"api_key": "[REDACTED]", "token": "[REDACTED]"}
    assert fields["url"].endswith("access_token=[REDACTED]&limit=1")
    assert fields["x-api-key"] == "[REDACTED]"
