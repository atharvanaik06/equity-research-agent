"""Read-only comparison of saved evaluation checkpoints in Streamlit."""

import json
from hashlib import sha256
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

from equity_research.evaluation import SUPPORTED_ARCHITECTURES, summarize_cases

LABELS = {"workflow": "Multi-agent", "single_agent": "Single-call baseline", "hybrid": "Hybrid"}
COLORS = {"workflow": "#47d7b5", "single_agent": "#829fff", "hybrid": "#ffc780"}
TONES = {"workflow": "green", "single_agent": "blue", "hybrid": "orange"}
BUNDLES = {
    "V2 · Recovered": ("evaluation-v2-development.json", "evaluation-v2-holdout-recovered.json"),
    "V1 · Original": (
        "evaluation-2026-12-21-development.json",
        "evaluation-2026-12-21-holdout.json",
    ),
}


@st.cache_resource(max_entries=12, show_spinner=False)
def _checkpoint(path: Path, modified: int):
    """Cache read-only snapshots until the evaluator replaces the file."""
    return json.loads(path.read_bytes())


def checkpoints(directory: Path):
    """Offer matching development and holdout reports together, plus individual runs."""
    reports = {}
    for path in sorted(directory.glob("*.json")):
        if path.name.endswith(".summary.json"):
            continue
        try:
            data = _checkpoint(path, path.stat().st_mtime_ns)
            if (
                isinstance(data, dict)
                and data.get("schema_version") == 1
                and data.get("cases")
                and "configuration" in data
            ):
                reports[path.name] = data
        except (ValueError, OSError):
            continue
    groups = {}
    for title, names in BUNDLES.items():
        if all(name in reports for name in names):
            groups[title] = names
    groups.update({name: (name,) for name in reports})
    return groups, reports


def combine(reports, names):
    """Disallow overlapping questions or mismatched settings in a combined view."""
    config = reports[names[0]]["configuration"]
    cases = []
    for name in names:
        report = reports[name]
        settings = report["configuration"]
        for key in ("dataset_sha256", "research_settings", "judge_settings", "architectures"):
            if settings.get(key) != config.get(key):
                raise ValueError("Incompatible checkpoints")
        cases.extend(report["cases"])
    if len({case["case_id"] for case in cases}) != len(cases):
        raise ValueError("Duplicate questions")
    modes = tuple(mode for mode in SUPPORTED_ARCHITECTURES if all(mode in c for c in cases))
    if not modes:
        raise ValueError("Missing architecture data")
    return config, cases, modes


def references(directory, digest):
    """Only attach expected answers when the reference file matches the run exactly."""
    for path in directory.glob("*.json"):
        raw = path.read_bytes()
        if sha256(raw).hexdigest() == digest:
            return {case["case_id"]: case["expected_findings"] for case in json.loads(raw)["cases"]}
    return {}


def reported_tokens(cases, mode):
    """Retain known model usage even when an interrupted call has no usage record."""
    amounts = [
        call
        for c in cases
        for call in c[mode].get("research", {}).get("usage", {}).get("calls", [])
    ]
    prompt = sum(call["prompt_tokens"] or 0 for call in amounts)
    output = sum(call["completion_tokens"] or 0 for call in amounts)
    missing = sum(
        call["prompt_tokens"] is None or call["completion_tokens"] is None for call in amounts
    )
    return prompt, output, missing


def percent(value):
    return "—" if value is None else f"{value:.1%}"


def overview(cases, summaries):
    """Separate finding accuracy, strict question passes and provider usage."""
    for column, (mode, score) in zip(st.columns(len(summaries)), summaries.items(), strict=True):
        usage = score["research_usage"]
        prompt, output, missing = reported_tokens(cases, mode)
        latency = usage["mean_latency_ms"]
        with column.container(border=True):
            st.markdown(f"**:{TONES[mode]}[{LABELS[mode]}]**")
            a, b = st.columns(2)
            a.metric("Finding accuracy", percent(score["finding_accuracy"]))
            b.metric("Claim support", percent(score["claim_support"]))
            st.caption(
                f"{score['correct_findings']} correct of {score['graded_findings']} graded · {score['expected_findings']} expected"
            )
            st.write(
                f"**{score['questions_passed']} / {score['questions_graded']}** strict passes · {len(cases)} questions"
            )
            st.caption(f"{usage['model_calls']} model calls · {prompt + output:,} reported tokens")
            if latency is not None:
                st.caption(
                    f"{latency / 1000:.2f}s average · ${usage['known_cost_usd']:.6f} reported research cost"
                )
            if missing or usage["unpriced_calls"]:
                st.caption(
                    f"{missing} calls missing token counts · {usage['unpriced_calls']} unpriced calls"
                )
            if "routing" in score:
                st.caption(
                    f"{score['routing']['escalations']} escalations · {score['routing']['final_routes'].get('single_call', 0)} single-call finishes"
                )
    if {"workflow", "single_agent"} <= summaries.keys():
        full = summaries["workflow"]
        baseline = summaries["single_agent"]
        if full["finding_accuracy"] is not None and baseline["finding_accuracy"] is not None:
            difference = full["finding_accuracy"] - baseline["finding_accuracy"]
            extra = (
                full["research_usage"]["model_calls"] - baseline["research_usage"]["model_calls"]
            )
            st.caption(
                f"Multi-agent vs. single-call · {difference * 100:+.1f} percentage points in finding accuracy · {extra:+d} research calls"
            )
    if any(s["finding_accuracy"] is None for s in summaries.values()):
        st.warning(
            "Some findings are ungraded. Incomplete accuracy scores appear as a dash or a gap in the charts."
        )
    st.caption(
        "A strict pass requires every finding, claim, limitation and date check to pass. Research usage excludes grading and superseded attempts."
    )


def charts(cases, summaries):
    """Show category accuracy, reported tokens, latency distribution and cost tradeoffs."""
    categories = sorted({c["category"] for c in cases})
    by_category = [
        summarize_cases([c for c in cases if c["category"] == cat], tuple(summaries))
        for cat in categories
    ]
    accuracy, tokens, latency, cost = (go.Figure() for _ in range(4))
    for mode, score in summaries.items():
        name = LABELS[mode]
        color = COLORS[mode]
        group = [row[mode] for row in by_category]
        accuracy.add_bar(
            name=name,
            marker_color=color,
            x=[cat.capitalize() for cat in categories],
            y=[s["finding_accuracy"] for s in group],
            customdata=[[s["correct_findings"], s["graded_findings"]] for s in group],
            hovertemplate="%{x} · %{y:.1%}<br>%{customdata[0]} of %{customdata[1]}",
        )
        prompt, output, _ = reported_tokens(cases, mode)
        tokens.add_bar(
            name=name,
            marker_color=color,
            x=["Input", "Output"],
            y=[prompt, output],
            hovertemplate="%{x} · %{y:,} tokens",
        )
        measured = [c for c in cases if "research" in c[mode]]
        latency.add_box(
            name=name,
            marker_color=color,
            boxpoints="all",
            jitter=0.35,
            y=[c[mode]["research"]["usage"]["latency_ms"] / 1000 for c in measured],
            text=[c["case_id"] for c in measured],
            hovertemplate="%{text} · %{y:.2f}s",
        )
        usage = score["research_usage"]
        if (
            measured
            and score["finding_accuracy"] is not None
            and usage["unpriced_calls"] < usage["model_calls"]
        ):
            cost.add_scatter(
                name=name,
                mode="markers",
                marker={"size": 16, "color": color},
                x=[usage["known_cost_usd"] / len(measured)],
                y=[score["finding_accuracy"]],
                hovertemplate="$%{x:.6f} per question · %{y:.1%}",
            )
    accuracy.update_yaxes(tickformat=".0%", range=[0, 1.05])
    cost.update_yaxes(tickformat=".0%", title="Finding accuracy", range=[0, 1.05])
    cost.update_xaxes(
        tickprefix="$",
        tickformat=".5f",
        rangemode="tozero",
        title="Reported research USD per question",
    )
    latency.update_yaxes(title="Seconds", rangemode="tozero")
    tokens.update_yaxes(tickformat=",")
    figures = [
        ("Accuracy by category", accuracy),
        ("Reported research tokens", tokens),
        ("Research latency", latency),
        ("Cost vs. accuracy", cost),
    ]
    panels = [*st.columns(2), *st.columns(2)]
    for (title, fig), panel in zip(figures, panels, strict=True):
        with panel.container(border=True):
            st.markdown(f"**{title}**")
            if not fig.data:
                st.caption("Requires complete grading and reported prices.")
                continue
            fig.update_layout(
                height=320,
                margin={"t": 8, "l": 4, "r": 8, "b": 4},
                showlegend=fig is not latency,
                legend={"orientation": "h", "y": 1.17},
                bargap=0.3,
            )
            st.plotly_chart(fig, width="stretch", config={"displaylogo": False})


def expected_text(finding):
    """Render each supported reference type in the question explorer."""
    concept = finding.get("concept", "").replace("_", " ")
    if "expected_value" in finding:
        return f"{finding['ticker']} {concept} · {finding['period_end']} · {finding['expected_value']} {finding['unit']}"
    if "expected_order" in finding:
        order = " → ".join(item["ticker"] for item in finding["expected_order"])
        return f"{concept} · {finding['direction']} · {order}"
    if "latest_eligible_period_end" in finding:
        return f"Latest eligible period ending {finding['latest_eligible_period_end']} as of {finding['cutoff']}"
    for key in ("expected_claim", "expected_behavior", "expected_sign", "expected_direction"):
        if key in finding:
            return (concept + " · " if concept else "") + finding[key]
    return finding["kind"]


def verdict(value):
    return {True: "Pass", False: "Fail", None: "Pending"}[value]


def answer(entry, expected):
    """Display the original evidence-backed response and the grader's rationale."""
    research = entry.get("research", {})
    grade = entry.get("grade", {})
    result = research.get("result")
    if research.get("error"):
        st.error(f"Saved research error · {research['error']}")
    if grade.get("judge_error"):
        st.warning(f"Saved grading error · {grade['judge_error']}")
    if result:
        st.markdown("**Generated answer**")
        for claim in result["report"]["claims"]:
            st.text(claim["text"])
            st.caption(" · ".join(claim["evidence_ids"]))
        for gap in result["limitations"]:
            st.text(gap)
        values = [*result["calculations"], *result["facts"]]
        if values:
            st.dataframe(
                [
                    {
                        "Ticker": row["ticker"],
                        "Period end": row["period_end"],
                        "Metric": (row.get("formula") or row.get("metric")).replace("_", " "),
                        "Value": str(row["value"]),
                        "Unit": row["unit"],
                    }
                    for row in values
                ],
                hide_index=True,
            )
        with st.expander("Source evidence and calculation inputs"):
            st.json(
                {k: result[k] for k in ("facts", "calculations", "business_evidence")}, expanded=1
            )
    elif not research:
        st.info("Research pending.")
    if not grade:
        st.caption("Grading pending.")
        return
    if grade["question_passed"] is False:
        st.warning(
            "Strict check failed. Review the findings and the claim, limitation and date checks below."
        )
    st.markdown("**Finding verdicts**")
    for row in grade["findings"]:
        index = row["finding_index"]
        with st.container(border=True):
            st.markdown(
                f"**{verdict(row['correct'])}** · {row['kind'].replace('_', ' ').capitalize()}"
            )
            if index < len(expected):
                st.text(expected_text(expected[index]))
            st.caption(row.get("reason") or "Awaiting judgment.")
    with st.expander("Claim, limitation and date checks"):
        st.write("Date checks · " + verdict(grade["temporal_integrity"]))
        for field, title in (("claims", "Claim"), ("limitations", "Limitation")):
            for item in grade[field]:
                st.write(f"{title} {item['index'] + 1} · {verdict(item['supported'])}")
                st.text(item.get("reason") or "Awaiting judgment.")
    with st.expander("Model calls and usage"):
        st.json({"research": research.get("usage"), "judge": grade["judge_usage"]}, expanded=1)


def explorer(cases, modes, refs):
    st.subheader("Question explorer")
    failures = sum(
        any(case[mode].get("grade", {}).get("question_passed") is False for mode in modes)
        for case in cases
    )
    st.caption(
        f"{failures} of {len(cases)} questions failed at least one strict check across the selected architectures."
    )
    search, status = st.columns([2, 1])
    query = (
        search.text_input("Search questions", placeholder="Case ID, company or keyword")
        .strip()
        .casefold()
    )
    outcome = status.selectbox("Strict result", ["All", "Any failure", "All passed", "Any pending"])
    choices = {}
    for case in cases:
        if query not in (case["case_id"] + " " + case["question"]).casefold():
            continue
        results = [case[m].get("grade", {}).get("question_passed") for m in modes]
        if {
            "All": True,
            "Any failure": False in results,
            "All passed": all(results),
            "Any pending": None in results,
        }[outcome]:
            choices[case["case_id"]] = case
    if not choices:
        st.info("No matching questions.")
        return
    key = st.selectbox(
        "Inspect question", list(choices), format_func=lambda k: f"{k} · {choices[k]['question']}"
    )
    case = choices[key]
    st.text(case["question"])
    tabs = st.tabs(
        [
            LABELS[m] + " · " + verdict(case[m].get("grade", {}).get("question_passed"))
            for m in modes
        ]
    )
    for tab, mode in zip(tabs, modes, strict=True):
        with tab:
            answer(case[mode], refs.get(key, []))


def evaluations(root):
    """Load saved runs only. Reading or filtering the dashboard never starts a job."""
    st.title("Evaluations")
    groups, reports = checkpoints(root / "reports")
    if not groups:
        st.info("No saved evaluation checkpoints found in reports/.")
        return
    source, split_col, category_col = st.columns([2, 1, 1])
    selection = source.selectbox("Evaluation", list(groups))
    names = groups[selection]
    try:
        config, cases, modes = combine(reports, names)
        split = split_col.selectbox("Split", ["All", *sorted({c["split"] for c in cases})])
        cases = [c for c in cases if split == "All" or c["split"] == split]
        category = category_col.selectbox(
            "Category", ["All", *sorted({c["category"] for c in cases})]
        )
        cases = [c for c in cases if category == "All" or c["category"] == category]
        summaries = summarize_cases(cases, modes)
        st.caption(
            f"{len(cases)} questions · {config['research_settings']['model']} · {config['dataset_id']} · Saved results only"
        )
        overview(cases, summaries)
        if "single_agent" in modes:
            st.caption("The single-call baseline received a fixed retrieval plan.")
        if "hybrid" not in modes:
            st.caption("Hybrid results are unavailable for this evaluation.")
        charts(cases, summaries)
        with st.expander("Scoring and usage details"):
            st.caption(" · ".join(names))
            st.json(summaries, expanded=1)
        refs = references(root / "evaluations", config["dataset_sha256"])
        if not refs:
            st.caption("Matching reference dataset unavailable. Showing saved verdicts.")
        explorer(cases, modes, refs)
    except (ValueError, KeyError, TypeError, OSError):
        st.error("This checkpoint is incomplete or incompatible. Select another saved evaluation.")
