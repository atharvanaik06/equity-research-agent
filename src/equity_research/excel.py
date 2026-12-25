"""Create and verify native Excel workbooks through a local MCP server."""

import asyncio
import math
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from equity_research.models import ChartSpec, ExcelArtifact, Formula, ResearchResult
from equity_research.runtime import RunBudget, trace_call

HEADER_STYLE = {"bold": True, "font_color": "#FFFFFF", "fill_color": "#17365D"}
COLORS = ["#205A89", "#D07A30", "#46947F"]
WORKBOOK_NAME = "research.xlsx"
NUMBER_FORMAT = "#,##0.00"
PERCENT_FORMAT = "0.0%"


class ExcelExportError(RuntimeError):
    # Signals a failed or unavailable Excel workbook export.
    pass


def excel_requested(question: str) -> bool:
    """Recognize explicit requests for an Excel deliverable."""
    return bool(
        re.search(
            r"\.xlsx\b|\bxlsx\b|\b(?:in|as|to)\s+(?:an?\s+)?(?:microsoft\s+)?(?:excel|spreadsheet|workbook)\b"
            r"|\b(?:excel|spreadsheet)\s+(?:file|workbook|spreadsheet|format|report|chart|graph|dashboard)\b"
            r"|\b(?:export|save|create|generate|return|provide|make|build|produce)\b.{0,40}\b(?:spreadsheet|workbook|excel)\b",
            question,
            re.IGNORECASE,
        )
    )


def default_excel_path() -> Path:
    """Generate a unique timestamped path for an Excel research deliverable."""
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return Path("reports") / f"research-{stamp}-{uuid4().hex[:8]}.xlsx"


def _safe_text(value: str) -> str:
    """Escape spreadsheet formula prefixes when writing untrusted text into cells."""
    # The Excel MCP server interprets strings starting with '=' as formulas.
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def _column(index: int) -> str:
    """Convert a zero-based table column index to an Excel column letter."""
    # The workbook tables use at most twelve columns.
    return chr(ord("A") + index)


@dataclass
class Sheet:
    """A worksheet's rows, formatting, column widths and optional chart specification."""

    name: str
    rows: list[list]
    widths: list[int]
    formats: list[tuple[str, str]] = field(default_factory=list)
    chart: dict | None = None
    wrap_columns: list[str] = field(default_factory=list)


def _overview(result: ResearchResult) -> Sheet:
    """Create the workbook overview with research findings and limitations."""
    rows = [
        ["Section", "Details"],
        ["Question", result.request.question],
        ["Companies", ", ".join(result.request.tickers)],
        ["As of", result.request.as_of.isoformat()],
    ]
    rows.extend(
        ["Finding", f"{claim.text} [{', '.join(claim.evidence_ids)}]"]
        for claim in result.report.claims
    )
    rows.extend(["Limitation", gap] for gap in result.limitations)
    return Sheet("Overview", rows, [22, 110], wrap_columns=["B"])


def _fact_sheet(result: ResearchResult) -> Sheet:
    """Build an auditable worksheet of reported financial facts and source metadata."""
    rows = [
        [
            "Evidence ID",
            "Company",
            "Metric",
            "Period start",
            "Period end",
            "Value (USD)",
            "Filed",
            "Accession",
            "Taxonomy tag",
            "Prior comparison",
            "Source URL",
            "Retrieved at",
        ]
    ]
    rows.extend(
        [
            fact.id,
            fact.ticker,
            fact.metric.value,
            fact.period_start.isoformat(),
            fact.period_end.isoformat(),
            float(fact.value),
            fact.filed.isoformat(),
            fact.accession,
            fact.taxonomy_tag,
            fact.comparison_only,
            fact.source_url,
            fact.retrieved_at.isoformat(),
        ]
        for fact in result.facts
    )
    end = len(rows)
    formats = (
        [(f"F2:F{end}", "#,##0.00"), (f"D2:E{end}", "yyyy-mm-dd"), (f"G2:G{end}", "yyyy-mm-dd")]
        if end > 1
        else []
    )
    return Sheet("Financial facts", rows, [46, 12, 26, 15, 15, 23, 15, 24, 48, 19, 70, 28], formats)


def _calculation_sheet(result: ResearchResult) -> Sheet:
    """Build a worksheet of calculated metrics, expressions and input evidence."""
    rows = [
        ["Evidence ID", "Company", "Formula", "Period end", "Value", "Unit", "Expression", "Inputs"]
    ]
    formats = []
    for unit in sorted({calculation.unit for calculation in result.calculations}):
        start = len(rows) + 1
        for item in result.calculations:
            if item.unit == unit:
                number = item.value / 100 if unit == "%" else item.value
                rows.append(
                    [
                        item.id,
                        item.ticker,
                        item.formula.value,
                        item.period_end.isoformat(),
                        float(number),
                        unit,
                        item.expression,
                        ", ".join(item.evidence_ids),
                    ]
                )
        formats.append((f"E{start}:E{len(rows)}", PERCENT_FORMAT if unit == "%" else NUMBER_FORMAT))
    if len(rows) > 1:
        formats.append((f"D2:D{len(rows)}", "yyyy-mm-dd"))
    return Sheet("Calculations", rows, [48, 12, 28, 15, 23, 12, 48, 80], formats)


def _business_sheet(result: ResearchResult) -> Sheet:
    """Build a source-evidence worksheet with the cited business passages."""
    rows = [
        [
            "Evidence ID",
            "Title",
            "Published",
            "Retrieved at",
            "Source URL",
            "Search queries",
            "Evidence type",
            "Relevance",
            "Passage",
        ]
    ]
    rows.extend(
        [
            item.id,
            item.title,
            item.published_at.isoformat() if item.published_at else None,
            item.retrieved_at.isoformat(),
            item.source_url,
            ", ".join(item.queries),
            item.excerpt_kind,
            item.relevance_score,
            item.excerpt,
        ]
        for item in result.business_evidence
    )
    return Sheet(
        "Business evidence",
        rows,
        [28, 42, 15, 28, 65, 45, 20, 12, 110],
        wrap_columns=["B", "F", "I"],
    )


def _chart_specs(result: ResearchResult) -> list[ChartSpec]:
    """Select unique chart requests from the user's question and research plan."""
    if re.search(
        r"\b(?:no|without)\s+(?:any\s+)?(?:charts?|graphs?|plots?)\b",
        result.request.question,
        re.IGNORECASE,
    ):
        return []
    if result.plan.charts:
        specs = result.plan.charts
    else:
        question = result.request.question.lower()
        chart_type = "column" if len(result.request.tickers) > 1 else "line"
        for kind in ("bar", "column", "line"):
            if re.search(rf"\b{kind}\s+(?:chart|graph)\b", question):
                chart_type = kind
                break
        specs = [
            ChartSpec(concept=concept, chart_type=chart_type)
            for concept in [*result.plan.metrics, *result.plan.formulas]
        ]
    unique = {(spec.concept, spec.chart_type): spec for spec in specs}
    return list(unique.values())


def _chart_sheet(result: ResearchResult, spec: ChartSpec, index: int) -> Sheet | None:
    """Prepare compatible series, units, formatting and the native Excel chart specification."""
    items = (
        [item for item in result.calculations if item.formula == spec.concept]
        if isinstance(spec.concept, Formula)
        else [
            fact
            for fact in result.facts
            if fact.metric == spec.concept and not fact.comparison_only
        ]
    )
    if not items or len({item.unit for item in items}) != 1:
        return None
    unit = items[0].unit
    largest = max(abs(item.value) for item in items)
    if unit == "%":
        divisor, label, number_format = Decimal(100), "%", PERCENT_FORMAT
    elif unit == "USD" and largest >= 10**9:
        divisor, label, number_format = Decimal(10**9), "USD billions", NUMBER_FORMAT
    elif unit == "USD" and largest >= 10**6:
        divisor, label, number_format = Decimal(10**6), "USD millions", NUMBER_FORMAT
    else:
        divisor, label, number_format = Decimal(1), unit, NUMBER_FORMAT
    tickers = [
        ticker for ticker in result.request.tickers if any(item.ticker == ticker for item in items)
    ]
    periods = sorted({item.period_end for item in items})
    values = {(item.period_end, item.ticker): float(item.value / divisor) for item in items}
    rows = [["Fiscal year end", *tickers]]
    rows.extend(
        [f"FY {period.isoformat()}", *(values.get((period, ticker)) for ticker in tickers)]
        for period in periods
    )
    concept_name = spec.concept.value.replace("_", " ").title()
    sheet_name = f"{index:02d} {concept_name}"[:31]
    chart_name = f"Research chart {index}"
    end_column = _column(len(tickers))
    options = {
        "title": f"{concept_name} ({label})",
        "width_cm": 22,
        "height_cm": 12,
        "legend": "bottom" if len(tickers) > 1 else "none",
        "colors": COLORS[: len(tickers)],
        "x_axis": {"title": "Fiscal year end"},
        "y_axis": {"title": label, "number_format": number_format},
    }
    if spec.chart_type == "line":
        options["markers"] = True
    chart = {
        "chart_type": spec.chart_type,
        "at": f"{_column(len(tickers) + 2)}2",
        "source": f"A1:{end_column}{len(rows)}",
        "name": chart_name,
        "options": options,
    }
    return Sheet(
        sheet_name,
        rows,
        [23, *([19] * len(tickers))],
        [(f"B2:{end_column}{len(rows)}", number_format)],
        chart,
    )


def _build_sheets(result: ResearchResult) -> tuple[list[Sheet], list[str]]:
    """Assemble the overview, charts and available evidence worksheets."""
    charts, gaps = [], []
    for spec in _chart_specs(result):
        sheet = _chart_sheet(result, spec, len(charts) + 1)
        if sheet:
            charts.append(sheet)
        else:
            gaps.append(
                f"Excel chart unavailable for {spec.concept.value}: no compatible numerical data."
            )
    if not charts and not re.search(
        r"\b(?:no|without)\s+(?:any\s+)?(?:charts?|graphs?|plots?)\b",
        result.request.question,
        re.IGNORECASE,
    ):
        gaps.append("No numerical charts were available for the selected research.")
    overview = _overview(result)
    overview.rows.extend(["Limitation", gap] for gap in gaps)
    sheets = [overview, *charts]
    if result.facts:
        sheets.append(_fact_sheet(result))
    if result.calculations:
        sheets.append(_calculation_sheet(result))
    if result.business_evidence:
        sheets.append(_business_sheet(result))
    return sheets, gaps


async def _write_workbook(folder: Path, sheets: list[Sheet], budget: RunBudget) -> None:
    """Use a local Excel MCP session to write, format and verify the workbook."""
    try:
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client
    except ImportError as exc:
        raise ExcelExportError(
            "Install the Excel integration with pip install -e '.[excel]'."
        ) from exc

    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "excel_mcp",
            "stdio",
            "--allow-dir",
            str(folder),
            "--tools",
            "workbooks,data,formatting,charts",
            "--log-level",
            "ERROR",
        ],
        cwd=str(folder),
    )
    async with asyncio.timeout(budget.remaining()):
        async with (
            stdio_client(params) as streams,
            ClientSession(*streams, read_timeout_seconds=budget.remaining()) as session,
        ):
            with trace_call(
                budget,
                "Excel MCP initialize",
                run_type="tool",
                inputs={"transport": "stdio"},
            ) as span:
                await session.initialize()
                span.finish({"initialized": True})

            async def call(tool_name: str, **arguments) -> dict:
                """Invoke a traced Excel MCP tool and check its structured response."""
                params = {"path": WORKBOOK_NAME, **arguments}
                with trace_call(
                    budget,
                    f"Excel MCP: {tool_name}",
                    run_type="tool",
                    inputs=params,
                ) as span:
                    response = await session.call_tool(
                        tool_name,
                        params,
                        read_timeout_seconds=budget.remaining(),
                    )
                    if response.is_error:
                        detail = next(
                            (item.text for item in response.content if hasattr(item, "text")), ""
                        )
                        raise ExcelExportError(f"Excel MCP {tool_name} failed: {detail}")
                    if not isinstance(response.structured_content, dict):
                        raise ExcelExportError(
                            f"Excel MCP {tool_name} returned no structured result."
                        )
                    span.finish(response.structured_content)
                    return response.structured_content

            await call("create_workbook", sheets=[sheet.name for sheet in sheets])
            for sheet in sheets:
                rows = [
                    [_safe_text(value) if isinstance(value, str) else value for value in row]
                    for row in sheet.rows
                ]
                await call("write_range", sheet=sheet.name, at="A1", rows=rows)
                await call(
                    "format_range",
                    sheet=sheet.name,
                    range=f"A1:{_column(len(rows[0]) - 1)}1",
                    style=HEADER_STYLE,
                )
                layout = {
                    "column_widths_chars": {
                        _column(i): width for i, width in enumerate(sheet.widths)
                    },
                    "freeze_panes": "A2",
                }
                if sheet.wrap_columns:
                    wrapped = [ord(column) - ord("A") for column in sheet.wrap_columns]
                    layout["row_heights_pt"] = {
                        str(row_index): min(
                            400,
                            max(
                                32,
                                17
                                * max(
                                    math.ceil(len(str(row[column] or "")) / sheet.widths[column])
                                    + 1
                                    for column in wrapped
                                ),
                            ),
                        )
                        for row_index, row in enumerate(rows[1:], start=2)
                    }
                await call("set_sheet_layout", sheet=sheet.name, layout=layout)
                for column in sheet.wrap_columns:
                    if len(rows) > 1:
                        await call(
                            "format_range",
                            sheet=sheet.name,
                            range=f"{column}2:{column}{len(rows)}",
                            style={"wrap_text": True, "vertical_alignment": "top"},
                        )
                for cell_range, number_format in sheet.formats:
                    await call(
                        "format_range",
                        sheet=sheet.name,
                        range=cell_range,
                        style={"number_format": number_format},
                    )
                if sheet.chart:
                    await call("create_chart", sheet=sheet.name, **sheet.chart)
                    described = await call("describe_sheet", sheet=sheet.name)
                    charts = described.get("charts", [])
                    expected_series = [
                        f"'{sheet.name}'!${_column(column)}$2:${_column(column)}${len(rows)}"
                        for column in range(1, len(rows[0]))
                    ]
                    if not any(
                        chart["name"] == sheet.chart["name"]
                        and chart["type"] == sheet.chart["chart_type"]
                        and chart.get("series") == expected_series
                        for chart in charts
                    ):
                        raise ExcelExportError(f"Excel chart verification failed for {sheet.name}.")
                    actual = await call("read_range", sheet=sheet.name, range=sheet.chart["source"])
                    _verify_chart_data(rows, actual["values"], sheet.name)
                elif sheet.name in {"Financial facts", "Calculations"}:
                    column = 5 if sheet.name == "Financial facts" else 4
                    letter = _column(column)
                    actual = await call(
                        "read_range", sheet=sheet.name, range=f"{letter}2:{letter}{len(rows)}"
                    )
                    _verify_chart_data(
                        [[row[column]] for row in rows[1:]], actual["values"], sheet.name
                    )


def _verify_chart_data(expected: list[list], actual: list[list], sheet: str) -> None:
    """Compare Excel readback values with the research values within numeric tolerance."""
    if len(expected) != len(actual):
        raise ExcelExportError(f"Excel chart row count differs for {sheet}.")
    for expected_row, actual_row in zip(expected, actual, strict=True):
        padded = actual_row + [None] * (len(expected_row) - len(actual_row))
        for first, second in zip(expected_row, padded, strict=True):
            if isinstance(first, (float, int)) and isinstance(second, (float, int)):
                matches = math.isclose(first, second, rel_tol=1e-12, abs_tol=1e-12)
            else:
                matches = first == second
            if not matches:
                raise ExcelExportError(
                    f"Excel chart values differ from research evidence for {sheet}."
                )


def export_excel(
    result: ResearchResult, destination: Path, budget: RunBudget
) -> tuple[ExcelArtifact, list[str]]:
    """Write an isolated workbook, verify native charts, then publish it to the requested path."""
    destination = destination.expanduser().resolve()
    if destination.suffix.lower() != ".xlsx":
        raise ExcelExportError("Excel output requires an .xlsx file path.")
    if destination.exists():
        raise ExcelExportError(f"Excel destination already exists: {destination}")
    if not (result.facts or result.business_evidence or result.calculations):
        raise ExcelExportError("No usable research evidence is available for Excel export.")
    sheets, gaps = _build_sheets(result)
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".excel-research-", dir=destination.parent) as directory:
            folder = Path(directory)
            asyncio.run(_write_workbook(folder, sheets, budget))
            budget.remaining()
            # Atomic publication, with no overwrite if another run chose the same path.
            destination.hardlink_to(folder / WORKBOOK_NAME)
    except Exception as exc:  # External MCP and filesystem boundary
        while isinstance(exc, BaseExceptionGroup):
            exc = exc.exceptions[0]
        detail = str(exc) if isinstance(exc, ExcelExportError) else f"{type(exc).__name__}: {exc}"
        raise ExcelExportError(f"Excel export failed: {detail}") from exc
    return ExcelArtifact(
        path=str(destination), chart_sheets=[sheet.name for sheet in sheets if sheet.chart]
    ), gaps
