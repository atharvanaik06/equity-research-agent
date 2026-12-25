"""Streamlit views for the graph, live execution and local trace journal."""

import json
import time
from datetime import datetime

import plotly.graph_objects as go
import streamlit as st

from equity_research.models import ResearchResult

# Labels, execution mechanism, responsibilities and principal state fields.
NODES = {
    "router": (
        "Router",
        "Python",
        "Choose the initial route from the request and output format.",
        "request, architecture",
        "routing, plan",
    ),
    "planner": (
        "Planner",
        "Model",
        "Choose metrics, formulas, queries and Excel charts. Replan if coverage is incomplete.",
        "request, routing, facts",
        "plan, queries, planning_gaps",
    ),
    "financial_researcher": (
        "Financial research",
        "SEC EDGAR",
        "Retrieve eligible annual financial facts, with filing dates and sources.",
        "request, plan, financial_refresh",
        "facts, financial_gaps",
    ),
    "business_researcher": (
        "Business research",
        "SEC filings · Tavily",
        "Retrieve relevant passages and record attempted queries.",
        "request, queries",
        "business_evidence, business_gaps",
    ),
    "quantitative_analyst": (
        "Calculations",
        "Python · Decimal",
        "Calculate ratios, growth and cash flows from compatible facts.",
        "facts, plan",
        "calculations, calculation_gaps",
    ),
    "evidence_ready": (
        "Evidence check",
        "Python",
        "Join parallel branches and test financial coverage before choosing the next step.",
        "facts, calculations, business_evidence, routing",
        "fast_target_ids, fast_comparisons",
    ),
    "supervisor": (
        "Supervisor",
        "Model",
        "Check gaps and authorize at most one supplemental pass.",
        "plan, facts, business_evidence, calculations",
        "review, review_round, queries",
    ),
    "fast_writer": (
        "Fast writer",
        "Model + Python",
        "Select evidence IDs. Render the numbers and validate citations locally. Escalate invalid selections.",
        "fast_target_ids, fast_comparisons",
        "report, routing",
    ),
    "writer": (
        "Report writer",
        "Model + Python",
        "Draft findings and check the cited values and sources.",
        "plan, facts, business_evidence, calculations, review",
        "report, claim_issues",
    ),
    "claim_verifier": (
        "Claim verifier",
        "Model",
        "Check semantic support for each remaining claim.",
        "report, evidence",
        "report, claim_issues",
    ),
    "claim_repair": (
        "Claim repair",
        "Model + Python",
        "Correct rejected claims once and repeat both checks.",
        "report, claim_issues",
        "report, claim_issues",
    ),
    "excel_exporter": (
        "Excel export",
        "Excel MCP",
        "Build and verify the requested workbook and charts.",
        "excel_output, plan, report",
        "excel_artifact, excel_gaps",
    ),
}
COLORS = {
    "Running": "#63acff",
    "Complete": "#47d7b5",
    "Failed": "#ff808e",
    "Skipped": "#8896ac",
    "Retry": "#ffc46b",
    "Escalated": "#ffc46b",
    "Interrupted": "#ff808e",
    "Pending": "#65758e",
}
ROUTES = {"single_call": "Single call", "multi_agent": "Multi-agent"}
EDGES = [
    ("router", "planner", "full"),
    ("router", "financial_researcher", "fast"),
    ("planner", "financial_researcher", ""),
    ("planner", "business_researcher", ""),
    ("financial_researcher", "quantitative_analyst", ""),
    ("quantitative_analyst", "evidence_ready", ""),
    ("business_researcher", "evidence_ready", ""),
    ("evidence_ready", "planner", "replan"),
    ("evidence_ready", "supervisor", "review"),
    ("evidence_ready", "writer", "covered"),
    ("evidence_ready", "fast_writer", "fast"),
    ("supervisor", "financial_researcher", "retry"),
    ("supervisor", "business_researcher", "retry"),
    ("supervisor", "writer", ""),
    ("fast_writer", "writer", "escalate"),
    ("writer", "claim_verifier", ""),
    ("claim_verifier", "claim_repair", "repair"),
    ("claim_verifier", "excel_exporter", "Excel"),
    ("claim_repair", "excel_exporter", "Excel"),
]


def label(name):
    return NODES[name][0] if name in NODES else name


def status(span, ended):
    """Preserve retries and skipped branches as distinct outcomes."""
    if span["error"]:
        return "Failed"
    if not span["ended"]:
        return "Interrupted" if ended else "Running"
    if span["outputs"].get("skipped"):
        return "Skipped"
    updates = span["outputs"].get("state_updates", {})
    if updates.get("routing", {}).get("escalation_reason"):
        return "Escalated"
    if span["inputs"].get("attempt", 1) > 1 or (
        span["name"] == "supervisor" and (updates.get("queries") or updates.get("financial_needed"))
    ):
        return "Retry"
    return "Complete"


def diagram(spans=(), ended=False, selected=None, path_only=False):
    """Draw either all possible branches or the individual visits in execution order."""
    lines = [
        "digraph G {",
        'graph [bgcolor="transparent", nodesep=.38, ranksep=.28, pad=.12]',
        'node [shape=box, style="rounded,filled", fontname="Arial", fontsize=13, margin="0.16,0.09"]',
        'edge [color="#617693",fontname="Arial",fontcolor="#a4b3c8",fontsize=10,arrowsize=.65]',
    ]
    steps = [s for s in spans if s["name"] in NODES and not s["outputs"].get("skipped")]
    latest = {s["name"]: s for s in spans if s["name"] in NODES}
    latest.update({s["name"]: s for s in steps})
    visits = (
        [(f"n{i}", s["name"], s) for i, s in enumerate(steps)]
        if path_only
        else [(n, n, latest.get(n)) for n in NODES]
    )
    previous = {}
    for key, name, span in visits:
        state = status(span, ended) if span else "Pending"
        color = COLORS[state]
        text = label(name)
        if span:
            text += r"\n" + state
        width = 3 if name == selected or state == "Running" else 1.4
        if name == selected:
            color = "#47d7b5"
        font = "#edf4fa" if span or not spans else "#8996a9"
        lines.append(
            f'{key} [label="{text}", color="{color}", fontcolor="{font}", penwidth={width}, fillcolor="#172333"]'
        )
        if path_only:
            # Researchers can overlap. Both branches follow the latest plan or review.
            if name in {"financial_researcher", "business_researcher"}:
                parents = [previous.get("start")]
            elif name == "quantitative_analyst":
                parents = [previous.get("financial_researcher")]
            elif name == "evidence_ready":
                parents = [
                    previous.get("quantitative_analyst"),
                    previous.get("business_researcher"),
                ]
            else:
                parents = [previous.get("last")]
            for parent in filter(None, parents):
                lines.append(f"{parent} -> {key}")
            if name in {"router", "planner", "supervisor"}:
                previous = {"start": key}
            previous[name] = previous["last"] = key
    if not path_only:
        lines.append(
            'report [label="Final report",color="#47d7b5",fontcolor="#edf4fa",fillcolor="#10352f"]'
        )
        lines.append('fast_writer -> report [label="valid"]')
        lines.append('claim_verifier -> report [label="verified"]')
        lines.append("claim_repair -> report")
        lines.append("excel_exporter -> report")
        for source, target, condition in EDGES:
            constraint = "false" if condition in {"retry", "replan"} else "true"
            lines.append(f'{source} -> {target} [label="{condition}",constraint={constraint}]')
    if visits:
        st.graphviz_chart("\n".join([*lines, "}"]), width="stretch", height=550)
    else:
        st.caption("Waiting for the first workflow step…")


def architecture(history, runs):
    """Describe a selected component and its state contract."""
    st.title("Architecture")
    st.caption("Hybrid LangGraph workflow · Select a stage to inspect its responsibilities.")
    graph, info = st.columns([1.65, 1])
    run, spans = {}, []
    with info:
        name = st.selectbox("Inspect stage", list(NODES), format_func=label)
        if runs:
            options = {"": "No overlay", **{r["id"]: run_label(r) for r in runs}}
            selected = st.selectbox(
                "Highlight a recorded run", list(options), format_func=options.get
            )
            if selected:
                run, spans = history.read(selected)
        title, mechanism, description, inputs, outputs = NODES[name]
        with st.container(border=True):
            st.subheader(title)
            st.caption(mechanism)
            st.write(description)
            st.markdown("**Reads**")
            st.code(inputs, language=None, wrap_lines=True)
            st.markdown("**Writes**")
            st.code(outputs, language=None, wrap_lines=True)
        st.caption(
            "Financial and business research can run in parallel. A successful fast answer finishes after local validation. Full reports finish after verification, optional repair and any requested Excel export."
        )
    with graph:
        diagram(spans, run.get("ended"), name)


def elapsed(span, now):
    return max(0, (span["ended"] or now) - span["started"])


def timeline(run, spans, now):
    """Use wall-clock offsets so overlapping requests and retries remain visible."""
    fig = go.Figure()
    labels = [f"{i + 1}  {label(s['name'])}" for i, s in enumerate(spans)]
    states = [status(s, run["ended"]) for s in spans]
    fig.add_bar(
        y=labels,
        x=[elapsed(s, now) for s in spans],
        base=[s["started"] - run["started"] for s in spans],
        orientation="h",
        marker_color=[COLORS[state] for state in states],
        customdata=states,
        hovertemplate="%{y} · %{customdata}<br>%{x:.3f}s<extra></extra>",
    )
    fig.update_layout(
        height=max(210, len(spans) * 26 + 65),
        margin={"t": 5, "b": 5, "l": 0, "r": 8},
        yaxis_autorange="reversed",
        xaxis_title="Seconds from start",
        xaxis_rangemode="tozero",
    )
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})


def inspector(run, spans, now):
    """Inspect one immutable span, including node changes and nested call data."""
    st.subheader("Step inspector")
    by_id = {s["id"]: s for s in spans}
    names = {s["id"]: f"{i + 1} · {label(s['name'])}" for i, s in enumerate(spans)}
    key = st.selectbox(
        "Step or call", list(names), format_func=names.get, key="inspect_" + run["id"]
    )
    span = by_id[key]
    parent = names.get(span["parent"], "Research run")
    st.caption(
        f"{parent}  /  {span['kind'].upper()}  ·  {status(span, run['ended'])}  ·  {elapsed(span, now):.3f}s"
    )
    if span["error"]:
        st.error(span["error"])
    outputs = span["outputs"]
    if "state_updates" in outputs:
        changes = outputs["state_updates"]
        before = outputs.get("previous_values", {})
        changed = [field for field, value in changes.items() if before.get(field) != value]
        if changed:
            st.write("Changed fields")
            st.json(
                {key: {"before": before.get(key), "after": changes[key]} for key in changed},
                expanded=1,
            )
        else:
            st.caption("No state values changed.")
    with st.expander("Inputs", expanded=span["kind"] == "llm"):
        for message in span["inputs"].get("messages", []):
            st.caption(message["role"].upper())
            st.code(message["content"], language=None, wrap_lines=True)
        st.json({k: v for k, v in span["inputs"].items() if k != "messages"}, expanded=1)
    with st.expander("Outputs", expanded=span["kind"] != "chain"):
        st.json({k: v for k, v in outputs.items() if k != "previous_values"}, expanded=2)


def execution(run, spans):
    """Display current activity and reported consumption with partial usage flagged."""
    now = run["ended"] or time.time()
    st.caption(
        f"{run['status'].upper()}  /  {run['tickers']}  /  {ROUTES.get(run['route'], 'Routing')}  ·  {run['id'][:8]}"
    )
    st.text(run["question"])
    if run["demo"]:
        st.info("Offline demo · Synthetic data and simulated token counts. No provider charges.")
    if run["status"] == "Partial" and run["result"]:
        result = ResearchResult.model_validate_json(run["result"])
        for limitation in result.limitations:
            st.warning(limitation)
    if run["status"] == "Interrupted":
        st.warning(
            "The worker stopped before finishing. Recorded steps remain available. Review the request before submitting a new run."
        )
    if run["error"]:
        st.error(run["error"])
    active = [label(s["name"]) for s in spans if s["name"] in NODES and not s["ended"]]
    if active and not run["ended"]:
        st.info("Running · " + "  +  ".join(active), icon=":material/pending:")
    calls = [s for s in spans if s["kind"] == "llm"]
    usage = [s["outputs"].get("usage_metadata", {}) for s in calls]
    tokens = sum(u.get("input_tokens", 0) + u.get("output_tokens", 0) for u in usage)
    prices = [u["total_cost"] for u in usage if "total_cost" in u]
    partial = any("input_tokens" not in u or "output_tokens" not in u for u in usage)
    a, b, c, d, e = st.columns(5)
    a.metric("Elapsed", f"{elapsed(run, now):.2f}s")
    b.metric("Model calls", len(calls))
    c.metric("Reported tokens", f"{tokens:,}" + ("+" if partial else ""))
    d.metric("Reported cost", "Free" if run["demo"] else (f"${sum(prices):.6f}" if prices else "—"))
    nodes = [s for s in spans if s["name"] in NODES and not s["outputs"].get("skipped")]
    if run["ended"]:
        e.metric("Stages run", len(nodes))
    else:
        e.metric("Active stages", sum(s["ended"] is None for s in nodes))
    if not run["demo"] and len(prices) < len(calls):
        st.caption(
            f"{len(calls) - len(prices)} calls pending or unpriced. Totals include reported usage only."
        )
    decisions = [s["outputs"].get("state_updates", {}).get("routing") for s in spans]
    decision = next((r for r in reversed(decisions) if r), None)
    if decision:
        st.caption(decision["reason"])
        if decision.get("escalation_reason"):
            st.warning(decision["escalation_reason"])
    events = [s for s in spans if s["name"] != "equity_research"]
    graph, activity = st.columns([1.05, 1])
    with graph:
        view = st.segmented_control(
            "Workflow", ["Run path", "Full graph"], default="Run path", key=f"view_{run['id']}"
        )
        diagram(events, run["ended"], path_only=view != "Full graph")
    with activity:
        st.subheader("Activity")
        event_filter = st.segmented_control(
            "Activity filter",
            ["All", "Models", "Tools", "Issues"],
            default="All",
            key="filter_" + run["id"],
            label_visibility="collapsed",
        )
        with st.container(height=545):
            seen = False
            for s in reversed(events):
                state = status(s, run["ended"])
                if event_filter == "Models" and s["kind"] != "llm":
                    continue
                if event_filter == "Tools" and s["kind"] != "tool":
                    continue
                if event_filter == "Issues" and state not in {
                    "Failed",
                    "Escalated",
                    "Retry",
                    "Interrupted",
                }:
                    continue
                attempt = s["inputs"].get("attempt", 1)
                seen = True
                suffix = f" · attempt {attempt}" if attempt > 1 else ""
                tone = {
                    "Running": "blue",
                    "Complete": "green",
                    "Failed": "red",
                    "Skipped": "gray",
                }.get(state, "orange")
                if st.button(
                    f"**{label(s['name'])}** · :{tone}[{state}]",
                    type="tertiary",
                    key="event_" + s["id"],
                ):
                    st.session_state["inspect_" + run["id"]] = s["id"]
                st.caption(
                    f"+{s['started'] - run['started']:.2f}s  ·  {s['kind'].upper()}{suffix}  ·  {elapsed(s, now):.3f}s"
                )
            if not seen:
                st.caption("No matching events yet.")
    if events:
        inspector(run, events, now)
        with st.expander("Execution timeline", expanded=bool(run["ended"])):
            timeline(run, events, now)
    if run["ended"]:
        st.download_button(
            "Download trace",
            json.dumps(
                {
                    "run": {
                        k: v for k, v in run.items() if k not in {"result", "owner", "workspace"}
                    },
                    "spans": spans,
                },
                indent=2,
            ),
            f"trace-{run['id']}.json",
            "application/json",
            on_click="ignore",
        )


def run_label(run):
    when = datetime.fromtimestamp(run["started"]).strftime("%d %b %H:%M:%S")
    return f"{when} · {run['tickers']} · {run['status']} · {run['id'][:6]}"


def history_page(history, runs, show_report):
    """Filter the persistent journal and reopen a saved report without rerunning it."""
    st.title("Trace history")
    if not runs:
        st.info("Run research or start the offline demo to record your first trace.")
        return
    search = st.text_input("Search questions or tickers").strip().casefold()
    a, b, c, d = st.columns(4)
    route = a.selectbox("Final route", ["All", *ROUTES.values()])
    state = b.selectbox("Status", ["All", *sorted({r["status"] for r in runs})])
    dates = c.date_input("Date range", value=())
    mode = d.selectbox("Research mode", ["All", "Live", "Demo"])
    rows = []
    for r in runs:
        day = datetime.fromtimestamp(r["started"]).date()
        if dates and (day < dates[0] or day > dates[-1]):
            continue
        if search not in (r["question"] + " " + r["tickers"]).casefold():
            continue
        if route != "All" and route != ROUTES.get(r["route"]):
            continue
        if state != "All" and state != r["status"]:
            continue
        if mode != "All" and bool(r["demo"]) != (mode == "Demo"):
            continue
        rows.append(r)
    if not rows:
        st.info("No matching runs.")
        return
    st.caption(
        f"{len(rows)} matching runs · Choose a saved run below to inspect calls and download its trace."
    )
    st.dataframe(
        [
            {
                "Started": datetime.fromtimestamp(r["started"]).strftime("%Y-%m-%d %H:%M:%S"),
                "Tickers": r["tickers"],
                "Question": r["question"],
                "Mode": "Demo" if r["demo"] else "Live",
                "Workflow": r["architecture"],
                "Route": ROUTES.get(r["route"], "—"),
                "Status": r["status"],
                "Calls": r["calls"],
                "Tokens": str(r["tokens"]) + ("+" if r["partial"] else "")
                if r["tokens"] is not None
                else "—",
                "Reported USD": f"{r['cost']:.6f}"
                if r["cost"] is not None and r["calls"] != r["unpriced"]
                else "—",
                "Seconds": round(r["ended"] - r["started"], 2) if r["ended"] else None,
            }
            for r in rows
        ],
        hide_index=True,
    )
    labels = {r["id"]: run_label(r) for r in rows}
    selected = st.selectbox("Open saved run", list(labels), format_func=labels.get)
    run, spans = history.read(selected)
    if run["result"]:
        with st.expander(
            "Saved demo report · Synthetic data" if run["demo"] else "Saved research report"
        ):
            show_report(ResearchResult.model_validate_json(run["result"]), False)
    execution(run, spans)
