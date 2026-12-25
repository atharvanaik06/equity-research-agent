from dataclasses import replace

import httpx
import pytest

from equity_research.benchmark import _fixture_response, _scripted_completion, benchmark_cases
from equity_research.business import BusinessResearcher
from equity_research.config import Settings
from equity_research.excel import ExcelExportError, excel_requested, export_excel
from equity_research.models import ChartSpec, Formula
from equity_research.providers import LiteLLMProvider
from equity_research.runtime import RunBudget
from equity_research.sec import SECResearcher
from equity_research.workflow import ResearchWorkflow


def test_recognizes_explicit_excel_output():
    assert excel_requested("Compare revenue and create a chart in Excel")
    assert excel_requested("Export an Excel workbook")
    assert excel_requested("Write the results to an .xlsx file")
    assert excel_requested("Plot the data in Microsoft Excel")
    assert not excel_requested("Analyze Microsoft's Excel product strategy")


@pytest.mark.parametrize("natural_request", [False, True])
def test_excel_mcp_creates_native_chart_from_verified_research(
    tmp_path, monkeypatch, natural_request
):
    pytest.importorskip("excel_mcp")
    openpyxl = pytest.importorskip("openpyxl")

    case = benchmark_cases()[0]
    case = replace(
        case,
        plan=case.plan.model_copy(
            update={
                # The planner may select a chart without also listing its formula.
                "formulas": [],
                "charts": [ChartSpec(concept=Formula.REVENUE_GROWTH, chart_type="line")],
            }
        ),
    )
    provider = LiteLLMProvider(Settings(), completion=_scripted_completion(case))
    path = tmp_path / "growth.xlsx"
    request = case.request
    if natural_request:
        request = request.model_copy(
            update={"question": request.question + " Create a line chart in Excel."}
        )
        monkeypatch.setattr("equity_research.workflow.default_excel_path", lambda: path)
    with httpx.Client(transport=httpx.MockTransport(_fixture_response)) as client:
        workflow = ResearchWorkflow(
            provider,
            SECResearcher(client, "test contact@example.com"),
            BusinessResearcher(client, "test-key"),
        )
        result = workflow.run(request, excel_output=None if natural_request else path)

    assert result.excel_artifact is not None, result.limitations
    assert result.excel_artifact.path == str(path.resolve())
    assert len(result.excel_artifact.chart_sheets) == 1
    assert [item.value for item in result.calculations] == [25, 50]
    assert [call.schema_name for call in result.model_calls] == [
        "ResearchPlan",
        "ReportDraft",
        "ClaimReview",
    ]
    assert result.trace[-1].step == "excel_exporter"
    with path.open("rb") as stream:
        workbook = openpyxl.load_workbook(stream)
    try:
        sheet = workbook[result.excel_artifact.chart_sheets[0]]
        assert sheet["B2"].value == pytest.approx(0.25)
        assert sheet["B3"].value == pytest.approx(0.50)
        assert sheet["B2"].number_format == "0.0%"
        assert len(sheet._charts) == 1
        assert sheet._charts[0].series[0].val.numRef.f.endswith("$B$2:$B$3")
        assert "Financial facts" in workbook.sheetnames
        assert "Calculations" in workbook.sheetnames
    finally:
        workbook.close()

    original = path.read_bytes()
    with pytest.raises(ExcelExportError, match="already exists"):
        export_excel(result, path, RunBudget(10, 1000))
    assert path.read_bytes() == original


def test_excel_export_failure_preserves_research_result(tmp_path):
    case = benchmark_cases()[1]
    path = tmp_path / "existing.xlsx"
    path.write_bytes(b"existing file")
    provider = LiteLLMProvider(Settings(), completion=_scripted_completion(case))
    with httpx.Client(transport=httpx.MockTransport(_fixture_response)) as client:
        result = ResearchWorkflow(
            provider,
            SECResearcher(client, "test contact@example.com"),
            BusinessResearcher(client, "test-key"),
        ).run(case.request, excel_output=path)
    assert result.excel_artifact is None
    assert result.calculations and result.report.claims
    assert any("Excel export unavailable" in gap for gap in result.limitations)
    assert path.read_bytes() == b"existing file"


@pytest.mark.parametrize("chart_type", ["column", "bar"])
def test_excel_mcp_company_comparison_charts(tmp_path, chart_type):
    pytest.importorskip("excel_mcp")
    openpyxl = pytest.importorskip("openpyxl")
    case = benchmark_cases()[2]
    case = replace(
        case,
        plan=case.plan.model_copy(
            update={
                "charts": [ChartSpec(concept=Formula.OPERATING_MARGIN, chart_type=chart_type)],
            }
        ),
    )
    provider = LiteLLMProvider(Settings(), completion=_scripted_completion(case))
    path = tmp_path / "comparison.xlsx"
    with httpx.Client(transport=httpx.MockTransport(_fixture_response)) as client:
        result = ResearchWorkflow(
            provider,
            SECResearcher(client, "test contact@example.com"),
            BusinessResearcher(client, "test-key"),
        ).run(case.request, excel_output=path)
    assert result.excel_artifact is not None, result.limitations
    workbook = openpyxl.load_workbook(path)
    try:
        chart_sheet = workbook[result.excel_artifact.chart_sheets[0]]
        assert chart_sheet["B3"].value == pytest.approx(0.2)
        assert chart_sheet["C3"].value == pytest.approx(0.1)
        assert len(chart_sheet._charts[0].series) == 2
        assert chart_sheet._charts[0].type == ("col" if chart_type == "column" else "bar")
    finally:
        workbook.close()
