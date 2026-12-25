"""Local Streamlit workspace for the equity research workflow."""

import json
import os
import re
import sqlite3
from datetime import date
from pathlib import Path

import httpx
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv
from pydantic import ValidationError
from pydantic_settings import SettingsError

from equity_research.config import Settings
from equity_research.evaluation_ui import evaluations
from equity_research.excel import excel_requested
from equity_research.history import ActiveRun, History
from equity_research.models import Calculation, ResearchRequest, ResearchResult
from equity_research.routing import choose_route
from equity_research.runner import demo_case, launch
from equity_research.runtime import BudgetExceeded
from equity_research.sec import SECResearcher
from equity_research.spending import NANO, AppLimits, daily_usage
from equity_research.trace_ui import ROUTES, architecture, execution, history_page, run_label
from equity_research.web_access import safe_url, workbook_bytes, workspace_id

ROOT = Path(__file__).resolve().parent
SAMPLES = ROOT / "reports/evaluation-v2-development.json"
COLORS = ["#47d7b5", "#829fff", "#ffc780"]


@st.cache_data(ttl=86400, show_spinner="Loading SEC company names…")
def company_names(user_agent):
    """Load the public directory only when the user requests name search."""
    with httpx.Client(timeout=15) as client:
        return SECResearcher(client, user_agent).company_names()


def spending_panel(history, limits):
    """Show today's reported and reserved spending without making a provider request."""
    with history.connection() as db:
        amount, calls, runs, estimated = daily_usage(db)
    limit = float(limits.daily_usd)
    used = amount / NANO
    st.markdown("**Model budget today**")
    st.progress(min(1.0, used / limit) if limit else 1.0)
    st.text(f"${used:.5f} of ${limit:.4f} · ${max(0, limit - used):.5f} left")
    st.caption(f"{runs} runs · {calls} attempts · ${limits.max_run_usd} per question")
    if estimated:
        st.caption(f"{estimated} estimates included for pending or unpriced calls.")
    if used >= limit or not limits.max_run_usd:
        st.warning("Live model budget exhausted or disabled. Offline demos remain available.")
        return False
    return True


@st.cache_data(max_entries=1, show_spinner=False)
def examples(modified):
    """Re-parse the example checkpoint only when its modification time changes."""
    return {
        case["case_id"]: ResearchResult.model_validate(case["workflow"]["research"]["result"])
        for case in json.loads(SAMPLES.read_text())["cases"]
        if case["case_id"] in {"C01", "F02", "M01"}
    }


def sidebar(settings, history, runs, limits):
    """Keep paid research opt-in and make saved reports available offline."""
    with st.sidebar:
        st.markdown("### :material/monitoring:  Equity research")
        st.radio(
            "Workspace",
            ["Research", "Live execution", "Architecture", "Trace history", "Evaluations"],
            key="page",
            label_visibility="collapsed",
        )
        st.divider()
        available = spending_panel(history, limits)
        live = (
            st.toggle(
                "Enable live research",
                disabled=not available,
                help="Live runs use configured API keys. Limits estimate model charges only.",
            )
            and available
        )
        st.caption("API charges apply per run." if live else "Preview mode · Model calls disabled")
        if (
            st.session_state.page == "Research"
            and not st.session_state.names
            and st.button("Load SEC company names", icon=":material/search:")
        ):
            if not settings.sec_user_agent:
                st.warning("Set RESEARCH_SEC_USER_AGENT in .env first.")
            else:
                try:
                    st.session_state.names = company_names(settings.sec_user_agent)
                except (
                    httpx.HTTPError,
                    ValueError,
                    RuntimeError,
                    KeyError,
                    TypeError,
                    AttributeError,
                ):
                    st.warning("SEC directory unavailable. Enter tickers directly.")
        st.divider()
        if st.session_state.active:
            st.info("Research running · Open Live execution")
        elif st.button("Run offline demo", icon=":material/play_circle:", width="stretch"):
            demo = demo_case()
            submit(history, demo.request, settings, "hybrid", demo=demo)
        st.caption("Synthetic data · No API calls")
        if st.session_state.page != "Research":
            return live, {}
        recent = [r for r in runs if r["status"] in {"Complete", "Partial"}][:10]
        if recent:
            st.caption("RECENT REPORTS")
            for row in recent:
                label = (
                    ("Demo · " if row["demo"] else "")
                    + row["tickers"]
                    + " · "
                    + row["question"][:26]
                )
                if st.button(label, key=row["id"], help=run_label(row), width="stretch"):
                    st.session_state.selected = row["id"]
        samples = {}
        if SAMPLES.exists():
            try:
                samples = examples(SAMPLES.stat().st_mtime_ns)
            except (OSError, ValueError, KeyError, TypeError):
                st.caption("Saved examples unavailable.")
        if samples:
            st.caption("SAVED EXAMPLES")
            for key, title in [
                ("C01", "NVDA vs AMD"),
                ("F02", "AMD financials"),
                ("M01", "NVIDIA business drivers"),
            ]:
                if key in samples and st.button(
                    title, icon=":material/description:", width="stretch"
                ):
                    st.session_state.selected = key
        st.divider()
        st.caption("Configured model")
        st.text(settings.model)
    return live, samples


def submit(history, request, settings, architecture, workbook=False, demo=None):
    """Start once and move the session to its live monitor."""
    if st.session_state.active:
        return
    try:
        run_id = launch(history, request, settings, architecture, workbook, demo)
    except ActiveRun as exc:
        run_id = exc.args[0]
    except BudgetExceeded as exc:
        st.error(str(exc))
        return
    st.session_state.pop("retry_draft", None)
    st.session_state.active = run_id
    st.session_state.monitor = run_id
    st.session_state.next_page = "Live execution"
    st.rerun()


def composer(settings, live, history):
    """Preview routing locally and submit only on an explicit button click."""
    st.title("Research workspace")
    draft = st.session_state.get("retry_draft", {})
    if draft:
        st.info(
            "Review the original request below. Submitting starts a new run and may incur API charges."
        )
    with st.container(border=True):
        question = st.text_area(
            "Research question",
            value=draft.get("question", ""),
            max_chars=2000,
            height=96,
            placeholder="Compare NVIDIA and AMD’s operating margins and explain what drove revenue growth.",
        )
        left, right = st.columns([2, 1])
        names = st.session_state.names
        prior = draft.get("tickers", [])
        options = sorted(names) if names else ["NVDA", "AMD", "AAPL", "MSFT", "INTC"]
        symbols = left.multiselect(
            "Companies · up to 3",
            list(dict.fromkeys(options + prior)),
            default=prior,
            format_func=lambda symbol: f"{symbol} · {names[symbol]}" if symbol in names else symbol,
            accept_new_options=True,
            max_selections=3,
            placeholder="Enter a ticker and press Return",
        )
        mode = right.selectbox(
            "Workflow",
            ["Hybrid", "Multi-agent"],
            index=int(draft.get("architecture") == "workflow"),
        )
        architecture = "hybrid" if mode == "Hybrid" else "workflow"
        with st.expander("Advanced settings"):
            a, b = st.columns(2)
            cutoff = a.date_input(
                "Research as of",
                date.fromisoformat(draft["as_of"]) if draft.get("as_of") else date.today(),
                min_value=date(1990, 1, 1),
                max_value=date.today(),
            )
            years = b.selectbox(
                "Annual periods", [2, 3, 4, 5], index=draft.get("annual_periods", 3) - 2
            )
            model = st.text_input(
                "LiteLLM model",
                draft.get("model", settings.model)
                if history.workspace == "local"
                else settings.model,
                disabled=history.workspace != "local",
            )
            workbook = st.checkbox(
                "Create Excel workbook with Excel MCP", value=draft.get("excel", False)
            )
        tickers = list(dict.fromkeys(s.strip().upper() for s in symbols))
        valid = all(re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,14}", s) for s in tickers)
        if not valid:
            st.warning("Enter each ticker separately, for example NVDA or BRK-B.")
        ready = bool(question.strip() and tickers and valid and model.strip() and cutoff)
        info, action = st.columns([2, 1], vertical_alignment="center")
        if ready:
            request = ResearchRequest(
                question=question.strip(), tickers=tickers, as_of=cutoff, annual_periods=years
            )
            route, _ = choose_route(
                request, architecture=architecture, excel=workbook or excel_requested(question)
            )
            info.caption(f"Initial route · {ROUTES[route.initial_route]}  —  {route.reason}")
        else:
            info.caption("Enter a question and select at least one company.")
        if not live:
            info.caption("Enable live research in the sidebar to submit.")
        if action.button(
            "Run research",
            type="primary",
            icon=":material/arrow_forward:",
            width="stretch",
            disabled=not (live and ready) or bool(st.session_state.active),
        ):
            if not settings.sec_user_agent:
                st.error("Set RESEARCH_SEC_USER_AGENT in .env before running research.")
                return
            if (
                model.strip().startswith("openai/")
                and not settings.api_base
                and not os.getenv("OPENAI_API_KEY")
            ):
                st.error("Set OPENAI_API_KEY in .env before running OpenAI research.")
                return
            if names and (unknown := [ticker for ticker in tickers if ticker not in names]):
                st.error(
                    f"Missing from the loaded SEC directory: {', '.join(unknown)}. Check the ticker symbols."
                )
                return
            submit(
                history,
                request,
                settings.model_copy(update={"model": model.strip()}),
                architecture,
                workbook,
            )


def concept(row):
    """Use the same label for charts and source tables."""
    return (
        (row.formula if isinstance(row, Calculation) else row.metric)
        .value.replace("_", " ")
        .capitalize()
    )


def chart(rows, metric):
    """Compare fiscal periods while retaining exact reporting dates on hover."""
    fig = go.Figure()
    unit = rows[0].unit
    for color, ticker in zip(COLORS, dict.fromkeys(row.ticker for row in rows)):
        series = sorted(
            (row for row in rows if row.ticker == ticker), key=lambda row: row.period_end
        )
        fig.add_bar(
            name=ticker,
            x=[str(row.period_end.year) for row in series],
            y=[float(row.value) for row in series],
            marker_color=color,
            customdata=[[str(row.period_end), f"{row.value:,.2f} {unit}"] for row in series],
            hovertemplate="%{customdata[0]}<br>%{customdata[1]}<extra>%{fullData.name}</extra>",
        )
    fig.update_layout(
        title=metric,
        height=305,
        barmode="group",
        margin={"l": 8, "r": 8, "t": 45, "b": 10},
        legend={"orientation": "h"},
        yaxis_title=unit,
        yaxis_tickformat=".2f" if unit == "%" else "~s",
        yaxis_ticksuffix="%" if unit == "%" else "",
        hovermode="x unified",
        xaxis_type="category",
        xaxis_categoryorder="category ascending",
        xaxis_title="Fiscal year ended",
    )
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False})


def show_report(result, sample):
    """Present findings, financial evidence, sources and completed run diagnostics."""
    st.divider()
    st.caption(
        ("SAVED EXAMPLE" if sample else "SAVED REPORT") + f"   /   As of {result.request.as_of}"
    )
    st.subheader(result.report.title)
    st.text(result.request.question)
    findings, financials, sources, details = st.tabs(
        ["Findings", "Financials", "Sources", "Run details"]
    )
    rows = [*result.calculations, *result.facts]
    with findings:
        sources_by_id = {row.id: row for row in [*result.facts, *result.business_evidence]}
        operands = {row.id: row.evidence_ids for row in result.calculations}
        for claim in result.report.claims:
            with st.container(border=True):
                st.text(claim.text)
                cited = dict.fromkeys(
                    identifier
                    for key in claim.evidence_ids
                    for identifier in operands.get(key, [key])
                )
                with st.container(horizontal=True):
                    for identifier in cited:
                        source = sources_by_id.get(identifier)
                        if source and safe_url(source.source_url):
                            st.link_button(
                                identifier,
                                source.source_url,
                                type="tertiary",
                                icon=":material/open_in_new:",
                            )
                        else:
                            st.caption(identifier)
        if not result.report.claims:
            st.info("No verified narrative findings. Review the evidence and limitations.")
        if result.limitations:
            st.markdown("**Coverage and limitations**")
            for gap in result.limitations:
                st.text("• " + gap)
        groups = {}
        for row in rows:
            if not getattr(row, "comparison_only", False):
                groups.setdefault(concept(row), []).append(row)
        if groups:
            columns = st.columns(min(2, len(groups)))
            for col, metric in zip(columns, groups):
                with col:
                    chart(groups[metric], metric)
    with financials:
        if rows:
            st.dataframe(
                [
                    {
                        "Company": row.ticker,
                        "Period end": row.period_end,
                        "Metric": concept(row),
                        "Value": f"{row.value:,}",
                        "Unit": row.unit,
                        "Evidence": row.id,
                        "Use": "Growth input"
                        if getattr(row, "comparison_only", False)
                        else "Reported or calculated",
                    }
                    for row in rows
                ],
                hide_index=True,
            )
            for calc in result.calculations:
                with st.expander(calc.id):
                    st.text(calc.expression)
                    st.caption("Inputs · " + ", ".join(calc.evidence_ids))
        else:
            st.info("No financial data returned.")
    with sources:
        if not result.facts and not result.business_evidence:
            st.info("No source records returned.")
        for fact in result.facts:
            if safe_url(fact.source_url):
                st.link_button(fact.id, fact.source_url, icon=":material/open_in_new:")
            st.caption(f"{fact.taxonomy_tag} · Filed {fact.filed} · {fact.accession}")
        for item in result.business_evidence:
            if safe_url(item.source_url):
                st.link_button(item.id, item.source_url, icon=":material/open_in_new:")
            st.text(item.title)
            st.text(item.excerpt)
    with details:
        if result.routing:
            st.write(f"**{ROUTES[result.routing.final_route]}** · {result.routing.reason}")
            if result.routing.escalation_reason:
                st.text(result.routing.escalation_reason)
        calls = result.model_calls
        prices = [call.cost_usd for call in calls if call.cost_usd is not None]
        st.caption(
            f"{len(calls)} model calls · ${sum(prices):.6f} reported · {len(calls) - len(prices)} unpriced"
        )
        if calls:
            st.dataframe([call.model_dump() for call in calls], hide_index=True)
        if result.trace:
            st.dataframe([step.model_dump() for step in result.trace], hide_index=True)
        if result.langsmith_trace_id:
            st.text(f"LangSmith trace · {result.langsmith_trace_id}")
        for warning in result.tracing_warnings:
            st.text(warning)
    with st.container(horizontal=True):
        st.download_button(
            "Export JSON",
            result.model_dump_json(indent=2),
            "research.json",
            "application/json",
            on_click="ignore",
        )
        if result.excel_artifact and not sample:
            path = Path(result.excel_artifact.path)
            content = workbook_bytes(path, ROOT / "reports")
            if content:
                st.download_button(
                    "Download Excel",
                    content,
                    path.name,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    on_click="ignore",
                )
            else:
                st.warning(
                    "The workbook is missing or invalid. The JSON report is still available."
                )


@st.fragment(run_every=0.6)
def watch(history, run_id):
    """Refresh only the active trace, even if the user visits another page."""
    try:
        refresh_run(history, run_id)
    except (OSError, sqlite3.Error):
        st.warning(
            "Cannot read the local trace. Retrying automatically. The job may still be running."
        )
    except LookupError:
        st.session_state.active = None
        st.rerun()


def refresh_run(history, run_id):
    """Load the full trace only when the number of started or finished spans changes."""
    revision = (run_id, *history.progress(run_id))
    if revision[1] != "Running":
        run, _ = history.read(run_id, include_spans=False)
        st.session_state.pop("live_snapshot", None)
        st.session_state.active = None
        if run["result"]:
            st.session_state.selected = run_id
        st.rerun()
    if st.session_state.page == "Live execution":
        if st.session_state.get("live_revision") != revision:
            st.session_state.live_snapshot = history.read(run_id)
            st.session_state.live_revision = revision
        execution(*st.session_state.live_snapshot)


def workspace(history, settings, limits):
    """Navigation reads the journal and never resubmits a completed request."""
    st.session_state.setdefault("names", {})
    st.session_state.setdefault("selected", "C01")
    st.session_state.setdefault("active", None)
    if "next_page" in st.session_state:
        st.session_state.page = st.session_state.pop("next_page")
    runs = history.runs()
    if not st.session_state.active:
        st.session_state.active = next(
            (row["id"] for row in runs if row["status"] == "Running"), None
        )
    live, samples = sidebar(settings, history, runs, limits)
    page = st.session_state.page
    if page == "Live execution":
        st.title("Live execution")
    if st.session_state.active:
        watch(history, st.session_state.active)
    if page == "Research":
        composer(settings, live, history)
        selected = st.session_state.selected
        if selected in samples:
            show_report(samples[selected], True)
        elif len(selected) == 32:
            run, _ = history.read(selected, include_spans=False)
            if run["demo"]:
                st.info("Offline demo · This report uses synthetic data.")
            show_report(ResearchResult.model_validate_json(run["result"]), False)
    elif page == "Architecture":
        architecture(history, runs)
    elif page == "Evaluations":
        evaluations(ROOT)
    elif page == "Trace history":
        history_page(history, runs, show_report)
    elif not st.session_state.active:
        if not runs:
            st.info("Start the offline demo or submit a research question to see execution here.")
            return
        labels = {r["id"]: run_label(r) for r in runs}
        if st.session_state.get("monitor") not in labels:
            st.session_state.monitor = runs[0]["id"]
        selected = st.selectbox("Research run", list(labels), format_func=labels.get, key="monitor")
        run, spans = history.read(selected)
        if run["result"] and st.button("Open research report", icon=":material/description:"):
            st.session_state.selected = selected
            st.session_state.next_page = "Research"
            st.rerun()
        if not run["ended"]:
            st.session_state.active = selected
            st.rerun()
        if (
            run["status"] in {"Partial", "Failed", "Interrupted"}
            and not run["demo"]
            and st.button("Review and retry", icon=":material/refresh:")
        ):
            root = next((s["inputs"] for s in spans if s["name"] == "equity_research"), {})
            original = root.get(
                "request", {"question": run["question"], "tickers": run["tickers"].split(", ")}
            )
            model = next(
                (
                    s["inputs"]["model"]
                    for s in spans
                    if s["kind"] == "llm" and "model" in s["inputs"]
                ),
                settings.model,
            )
            st.session_state.retry_draft = {
                **original,
                "architecture": run["architecture"],
                "excel": root.get("excel_requested", False),
                "model": model,
            }
            st.session_state.next_page = "Research"
            st.rerun()
        execution(run, spans)


def main():
    st.set_page_config(
        page_title="Equity research", layout="wide", page_icon=":material/monitoring:"
    )
    st.html("""<style>
        .stMainBlockContainer {max-width: 1440px; padding-top: 3.75rem;}
        .stMain h1 {font-size: clamp(1.65rem, 3vw, 2.25rem); letter-spacing: -.035em;}
        .stMain h3 {letter-spacing: -.018em;}
        [data-testid="stMetricValue"] {font-size: clamp(1.25rem, 2.1vw, 1.9rem); font-variant-numeric: tabular-nums;}
        [data-testid="stSidebar"] [role="radiogroup"] label {
            width: 100%; padding: .45rem .7rem; border-radius: .5rem;
        }
        [data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) {
            background: #173b3c; color: #83e6cd;
        }
        @media (max-width: 720px) {
            .stMainBlockContainer {padding-inline: 1rem;}
            .stMain [data-testid="stHorizontalBlock"] {flex-wrap: wrap;}
            .stMain [data-testid="stColumn"] {min-width: min(100%, 16rem);}
        }
    </style>""")
    load_dotenv(ROOT / ".env")
    path = Path(os.getenv("RESEARCH_HISTORY_DB", ROOT / "reports/research.sqlite3"))
    try:
        limits = AppLimits()
        identity = workspace_id(limits.allowed_subjects)
        if st.session_state.get("workspace_id") != identity:
            st.session_state.clear()
            st.session_state.workspace_id = identity
        workspace(History(path, identity), Settings(), limits)
    except (SettingsError, ValidationError):
        st.error(
            "Could not validate the configured settings or saved report. Check .env and select another report."
        )
    except LookupError:
        st.session_state.active = None
        st.session_state.selected = "C01"
        st.warning("The selected run is unavailable. Reopen a run from Trace history.")
    except (OSError, sqlite3.Error) as exc:
        st.error(
            f"Local history unavailable ({type(exc).__name__}). Check the reports directory and reload."
        )


if __name__ == "__main__":
    main()
