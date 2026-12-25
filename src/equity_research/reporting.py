from equity_research.models import ResearchResult


def render_markdown(result: ResearchResult) -> str:
    """Render verified research findings, numeric tables, limitations and source references."""
    calculation_ids = {calculation.id for calculation in result.calculations}

    def reference(identifier: str) -> str:
        """Format a calculation anchor or evidence ID as a Markdown reference."""
        if identifier in calculation_ids:
            return f"[{identifier}](#{identifier.lower()})"
        return f"[{identifier}]"

    lines = [
        f"# {result.report.title}",
        "",
        f"Research as of {result.request.as_of}",
        "",
    ]
    if result.routing:
        routing = result.routing
        labels = {
            "single_call": "Single-call financial path",
            "multi_agent": "Multi-agent workflow",
        }
        lines.extend([f"**Research route** — {labels[routing.final_route]}", routing.reason, ""])
        if routing.escalation_reason:
            lines.extend(
                [f"Escalated from {labels[routing.initial_route]}. {routing.escalation_reason}", ""]
            )
    lines.extend(["## Findings", ""])
    for claim in result.report.claims:
        references = " ".join(reference(identifier) for identifier in claim.evidence_ids)
        lines.append(f"- {claim.text} {references}")
    if not result.report.claims:
        lines.append("No supported narrative findings were returned.")

    if result.facts:
        lines.extend(
            [
                "",
                "## Reported financial facts",
                "",
                "| Company | Period start | Period end | Metric | USD | Evidence |",
                "|---|---|---|---|---:|---|",
            ]
        )
        for fact in sorted(
            result.facts, key=lambda item: (item.ticker, item.period_end, item.metric)
        ):
            metric = fact.metric.value + (" (growth comparison)" if fact.comparison_only else "")
            lines.append(
                f"| {fact.ticker} | {fact.period_start} | {fact.period_end} | {metric} | "
                f"{fact.value:,} | [{fact.id}] |"
            )
    if result.calculations:
        lines.extend(
            [
                "",
                "## Calculations",
                "",
                "| Company | Period end | Metric | Result | Evidence |",
                "|---|---|---|---:|---|",
            ]
        )
        for calculation in result.calculations:
            display = f"{calculation.value:,.2f} {calculation.unit}"
            lines.append(
                f"| {calculation.ticker} | {calculation.period_end} | "
                f"{calculation.formula.value} | {display} | {reference(calculation.id)} |"
            )
    if result.limitations:
        lines.extend(["", "## Limitations", "", *(f"- {gap}" for gap in result.limitations)])

    lines.extend(["", "## Evidence", ""])
    for fact in result.facts:
        lines.append(f'[{fact.id}]: {fact.source_url} "{fact.taxonomy_tag}, filed {fact.filed}"')
    for item in result.business_evidence:
        lines.append(f"[{item.id}]: {item.source_url}")
    for calculation in result.calculations:
        inputs = " ".join(f"[{identifier}]" for identifier in calculation.evidence_ids)
        lines.extend(
            [
                "",
                f'<a id="{calculation.id.lower()}"></a>',
                f"- {calculation.id} — {calculation.expression}. Inputs {inputs}.",
            ]
        )
    return "\n".join(lines) + "\n"
