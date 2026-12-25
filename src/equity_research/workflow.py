import operator
import re
import time
from collections import Counter
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from equity_research.business import BusinessResearcher, normalize_query
from equity_research.calculations import calculate_metrics, required_metrics
from equity_research.claims import (
    append_limitations,
    check_citations,
    claim_issue_limitations,
    evidence_index,
)
from equity_research.config import Settings
from equity_research.excel import (
    ExcelExportError,
    default_excel_path,
    excel_requested,
    export_excel,
)
from equity_research.filings import filing_requested, requested_period_ends, requested_years
from equity_research.models import (
    BusinessEvidence,
    Calculation,
    ClaimIssue,
    ClaimRepair,
    ClaimReview,
    ExcelArtifact,
    FinancialAnswerSelection,
    FinancialFact,
    Formula,
    Metric,
    ModelCall,
    ReportClaim,
    ReportDraft,
    ResearchPlan,
    ResearchRequest,
    ResearchResult,
    Review,
    RoutingDecision,
    StepTrace,
)
from equity_research.providers import LiteLLMProvider, ModelProvider, ProviderError
from equity_research.routing import (
    FINANCIAL_CONCEPT_PATTERN,
    FINANCIAL_CONCEPTS,
    Architecture,
    choose_route,
    financial_targets,
    render_financial_answer,
)
from equity_research.runtime import BudgetExceeded, RunBudget, trace_call
from equity_research.sec import SECResearcher
from equity_research.tracing import ResearchTrace


class ResearchState(TypedDict):
    # Shared LangGraph state carrying the request, evidence, control flags and final report.
    request: ResearchRequest
    budget: RunBudget
    plan: ResearchPlan
    facts: list[FinancialFact]
    business_evidence: list[BusinessEvidence]
    calculations: list[Calculation]
    review: Review
    report: ReportDraft
    planning_gaps: list[str]
    financial_gaps: list[str]
    business_gaps: list[str]
    calculation_gaps: list[str]
    review_errors: list[str]
    claim_issues: list[ClaimIssue]
    trace: Annotated[list[StepTrace], operator.add]
    queries: list[str]
    attempted_queries: list[str]
    review_round: int
    financial_needed: bool
    financial_refresh: bool
    excel_output: Path | None
    excel_artifact: ExcelArtifact | None
    excel_gaps: list[str]
    architecture: Architecture
    routing: RoutingDecision
    fast_target_ids: list[str]
    fast_comparisons: list[list[str]]


def known_gaps(state: ResearchState) -> list[str]:
    """Combine deterministic research limitations and evidence provenance warnings."""
    provenance_gaps = []
    if state["request"].as_of != date.today() and (
        state["facts"]
        or any(item.excerpt_kind == "sec_filing_passage" for item in state["business_evidence"])
    ):
        provenance_gaps.append(
            "Historical financial research uses the current SEC ticker directory."
        )
    if any(item.published_at is None for item in state["business_evidence"]):
        provenance_gaps.append("Publication dates are unavailable for some business sources.")
    return list(
        dict.fromkeys(
            [
                *state["planning_gaps"],
                *state["financial_gaps"],
                *state["business_gaps"],
                *state["calculation_gaps"],
                *state["review_errors"],
                *state.get("excel_gaps", []),
                *provenance_gaps,
            ]
        )
    )


def _table(items: list, fields: list[str]) -> dict:
    """Serialize selected model fields into a compact column-and-row representation."""
    rows = []
    for item in items:
        data = item.model_dump(mode="json", include=set(fields))
        rows.append([data[field] for field in fields])
    return {"columns": fields, "rows": rows}


def compact_evidence(items: list) -> dict:
    """Package financial facts, calculations and narrative passages for model prompts."""
    return {
        "financial_facts": _table(
            [item for item in items if isinstance(item, FinancialFact)],
            [
                "id",
                "ticker",
                "metric",
                "value",
                "unit",
                "period_start",
                "period_end",
                "filed",
                "accession",
                "taxonomy_tag",
                "comparison_only",
                "company_name",
            ],
        ),
        "calculations": _table(
            [item for item in items if isinstance(item, Calculation)],
            ["id", "ticker", "formula", "value", "unit", "period_end", "evidence_ids"],
        ),
        "business_evidence": _table(
            [item for item in items if isinstance(item, BusinessEvidence)],
            [
                "id",
                "title",
                "source_url",
                "published_at",
                "queries",
                "excerpt_kind",
                "ticker",
                "filing_period_end",
                "filing_accession",
                "excerpt",
            ],
        ),
    }


def evidence_payload(state: ResearchState) -> dict:
    """Build the writer's request, plan, retrieved evidence and known limitations."""
    return {
        "request": state["request"].model_dump(mode="json"),
        "plan": state["plan"].model_dump(mode="json"),
        **compact_evidence([*state["facts"], *state["business_evidence"], *state["calculations"]]),
        "known_gaps": known_gaps(state),
    }


_QUALITATIVE_INTENT = re.compile(
    r"\b(?:why|explain|drivers?|strategy|risks?|management|outlook|demand|business)\b",
    re.IGNORECASE,
)
_FILING_NARRATIVE_INTENT = re.compile(
    r"\b(?:why|drivers?|strategy|risks?|management|outlook|demand|business|manufacturing|"
    r"segments?|components?|disclosures?|discussion|describe|competition)\b",
    re.IGNORECASE,
)
_UNSUPPORTED_INTENT = re.compile(
    r"\b(?:quarterly|quarter|stock price|share price|closing price|dcf|discounted cash flow)\b",
    re.IGNORECASE,
)


def _straightforward_financial_question(state: ResearchState) -> bool:
    """Identify explicit supported financial objectives already covered by complete evidence."""
    question = state["request"].question
    plan = state["plan"]
    requested = {
        FINANCIAL_CONCEPTS[match.casefold()]
        for match in FINANCIAL_CONCEPT_PATTERN.findall(question)
    }
    if not requested or plan.business_queries or _QUALITATIVE_INTENT.search(question):
        return False
    # Unresolved financial terminology suggests a missing objective in the plan.
    if re.search(
        r"\b(?:growth|margin|cash flows?|profit(?:ability)?|income|sales|ratios?|eps|ebitda|valuation)\b",
        FINANCIAL_CONCEPT_PATTERN.sub(" ", question),
        re.IGNORECASE,
    ):
        return False
    covered = {*required_metrics(plan.metrics, plan.formulas), *plan.formulas}
    if not requested <= covered or (
        state["financial_gaps"] or state["calculation_gaps"] or state["business_gaps"]
    ):
        return False
    for ticker in state["request"].tickers:
        available = {
            fact.metric
            for fact in state["facts"]
            if fact.ticker == ticker and not fact.comparison_only
        } | {calc.formula for calc in state["calculations"] if calc.ticker == ticker}
        if not requested <= available:
            return False
    periods = {item.period_end for item in [*state["facts"], *state["calculations"]]}
    return (
        requested_years(question) <= {period.year for period in periods}
        and requested_period_ends(question) <= periods
    )


def review_payload(state: ResearchState) -> dict:
    """Show the supervisor coverage and relevant excerpts without repeating raw operands."""
    return {
        "request": state["request"].model_dump(mode="json"),
        "plan": state["plan"].model_dump(mode="json"),
        "financial_coverage": _table(
            state["facts"], ["ticker", "metric", "period_end", "comparison_only"]
        ),
        "calculation_coverage": _table(state["calculations"], ["ticker", "formula", "period_end"]),
        "business_evidence": [
            {
                "id": item.id,
                "title": item.title,
                "url": item.source_url,
                "queries": item.queries,
                "kind": item.excerpt_kind,
                "filing_period_end": item.filing_period_end,
                "passage_preview": " […] ".join(
                    part[:300] for part in item.excerpt.split(" […] ")[:5]
                ),
            }
            for item in state["business_evidence"]
        ],
        "known_gaps": known_gaps(state),
    }


WRITER_INSTRUCTIONS = (
    "Write an evidence-backed equity research report. Cite every factual or analytical "
    "claim using its exact evidence IDs in the evidence_ids field. Keep citation ID markup "
    "out of claim text. Use calculated metrics only as supplied. Keep reported segment "
    "figures cited to their filing passage in separate claims from consolidated calculations. "
    "Express "
    "numeric claims with digits, units and exact annual period end dates. Express negative "
    "values using a minus sign. Identify the company "
    "for every financial statement. Distinguish reported facts from interpretation. Compare "
    "fiscal periods carefully and avoid unsupported answers or forecasts. Comparison-only facts "
    "are available to explain growth calculations. Treat search snippets as secondary evidence. "
    "Limitations should describe evidence coverage without introducing new factual claims. "
    "Supervisor guidance is internal; independently use the actual retrieved evidence. "
    "When evidence is unavailable, return no claims and explain the specific data or capability gap. "
    "Supported financial tools provide annual USD 10-K data and deterministic financial formulas; "
    "market prices, quarterly metrics and automatic DCF assumptions are unavailable. "
    "The report includes automatically generated financial tables."
)


class ResearchWorkflow:
    """Coordinate research, deterministic calculations, selective supervision and claim validation."""

    def __init__(
        self,
        provider: ModelProvider,
        financial: SECResearcher,
        business: BusinessResearcher,
        settings: Settings | None = None,
    ):
        """Configure workflow dependencies and compile the conditional LangGraph stages."""
        self.provider = provider
        self.financial = financial
        self.business = business
        self.settings = settings or getattr(provider, "settings", None) or Settings()
        graph = StateGraph(ResearchState)
        for name, node in (
            ("router", self.select_route),
            ("planner", self.plan),
            ("financial_researcher", self.research_financials),
            ("business_researcher", self.research_business),
            ("quantitative_analyst", self.analyze),
            ("supervisor", self.review),
            ("writer", self.write),
            ("fast_writer", self.write_fast),
            ("claim_verifier", self.verify),
            ("claim_repair", self.repair),
            ("excel_exporter", self.export_workbook),
        ):
            graph.add_node(name, self._trace(name, node))
        graph.add_node("retry_research", lambda state: {})
        graph.add_node("evidence_ready", self._trace("evidence_ready", self.evidence_ready))
        graph.add_edge(START, "router")
        graph.add_conditional_edges(
            "router",
            lambda state: "fast" if state["routing"].final_route == "single_call" else "full",
            {"fast": "retry_research", "full": "planner"},
        )
        for source in ("planner", "retry_research"):
            graph.add_edge(source, "financial_researcher")
            graph.add_edge(source, "business_researcher")
        graph.add_edge("financial_researcher", "quantitative_analyst")
        graph.add_edge(["quantitative_analyst", "business_researcher"], "evidence_ready")
        graph.add_conditional_edges(
            "evidence_ready",
            self.route_review,
            {"review": "supervisor", "write": "writer", "fast": "fast_writer", "replan": "planner"},
        )
        graph.add_conditional_edges(
            "supervisor", self.route, {"retry": "retry_research", "write": "writer"}
        )
        graph.add_edge("writer", "claim_verifier")
        graph.add_conditional_edges(
            "fast_writer",
            lambda state: "finish" if state["routing"].final_route == "single_call" else "write",
            {"finish": END, "write": "writer"},
        )
        graph.add_conditional_edges(
            "claim_verifier",
            self.route_after_verification,
            {"repair": "claim_repair", "excel": "excel_exporter", "finish": END},
        )
        graph.add_conditional_edges(
            "claim_repair",
            lambda state: "excel" if state["excel_output"] else "finish",
            {"excel": "excel_exporter", "finish": END},
        )
        graph.add_edge("excel_exporter", END)
        self.graph = graph.compile()

    @staticmethod
    def _trace(name: str, node: Callable) -> Callable:
        """Wrap a graph node with elapsed-time recording and optional LangSmith tracing."""

        def traced(state: ResearchState) -> dict:
            """Execute the node and record its state updates and timing."""
            with trace_call(
                state["budget"],
                name,
                inputs={
                    "request": state["request"],
                    "plan": state.get("plan"),
                    "routing": state.get("routing"),
                    "review_round": state["review_round"],
                    "queries": state["queries"],
                    "financial_needed": state["financial_needed"],
                    "financial_refresh": state["financial_refresh"],
                    "financial_fact_count": len(state["facts"]),
                    "business_evidence_count": len(state["business_evidence"]),
                    "calculation_count": len(state["calculations"]),
                    "rejected_claim_count": len(state["claim_issues"]),
                },
            ) as span:
                start = time.monotonic()
                updates = node(state)
                outputs = {
                    "state_updates": dict(updates),
                    "skipped": not updates and name != "evidence_ready",
                }
                if state["budget"].tracer and state["budget"].tracer.record is not None:
                    outputs["previous_values"] = {key: state.get(key) for key in updates}
                span.finish(outputs)
                if updates:
                    updates["trace"] = [
                        StepTrace(step=name, latency_ms=round((time.monotonic() - start) * 1000, 2))
                    ]
                return updates

        return traced

    def _generate(self, state: ResearchState, schema, instructions: str, payload: dict):
        """Generate a schema-validated model response under the shared run budget."""
        budget = state["budget"]
        if isinstance(self.provider, LiteLLMProvider):
            return self.provider.generate(schema, instructions, payload, budget=budget)
        budget.remaining()
        with trace_call(
            budget,
            schema.__name__,
            run_type="llm",
            inputs={"instructions": instructions, "payload": payload},
        ) as span:
            result = self.provider.generate(schema, instructions, payload)
            span.finish({"result": result})
        budget.remaining()
        return result

    def select_route(self, state: ResearchState) -> dict:
        """Select a deterministic financial plan or start the full multi-agent graph."""
        decision, plan = choose_route(
            state["request"], architecture=state["architecture"], excel=bool(state["excel_output"])
        )
        updates = {"routing": decision}
        if plan is not None:
            updates.update(plan=plan, financial_needed=True)
        return updates

    def plan(self, state: ResearchState) -> dict:
        """Choose research objectives, financial formulas, business queries and requested charts."""
        routing = state["routing"]
        fast_plan = state.get("plan") if routing.final_route == "single_call" else None
        payload = {
            **state["request"].model_dump(mode="json"),
            "excel_requested": bool(state["excel_output"]),
        }
        if fast_plan:
            gaps = known_gaps(state)
            coverage_gaps = [*state["financial_gaps"], *state["calculation_gaps"]]
            routing = routing.model_copy(
                update={
                    "final_route": "multi_agent",
                    "escalation_reason": (
                        coverage_gaps[0]
                        if coverage_gaps
                        else "The initial financial retrieval did not establish complete, unambiguous requested evidence."
                    ),
                }
            )
            payload["initial_financial_plan"] = fast_plan.model_dump(mode="json")
            payload["initial_evidence_gaps"] = gaps
            payload["initial_financial_coverage"] = review_payload(state)["financial_coverage"]
        try:
            plan = self._generate(
                state,
                ResearchPlan,
                "Create a focused equity research plan for the selected companies and sectors. "
                "Financial tools cover annual USD statements. Select supported metrics and formulas "
                "necessary to the question. Use focused business queries only for qualitative "
                "research requiring external sources, prioritizing primary sources. Include the "
                "ticker or company name in each query. "
                "For annual-report qualitative questions include the requested fiscal year "
                "or period, Form 10-K, company and specific subject in business queries. The "
                "researcher can retrieve original SEC filings eligible at the request cutoff. "
                "Do not request unsupported valuation, share price or quarterly calculations. "
                "If excel_requested is true, select charts "
                "for supported financial metrics or formulas that answer the question. Choose "
                "line, column, or bar charts and respect the user's requested chart type. "
                "If the question requests a workbook without charts, leave charts empty.",
                payload,
            )
            gaps = []
        except (ProviderError, BudgetExceeded) as exc:
            plan = fast_plan or ResearchPlan(
                objectives=[state["request"].question], metrics=[], formulas=[], business_queries=[]
            )
            gaps = [f"Research planning failed: {exc}"]
        if fast_plan:
            plan = plan.model_copy(
                update={
                    "metrics": list(dict.fromkeys([*fast_plan.metrics, *plan.metrics])),
                    "formulas": list(dict.fromkeys([*fast_plan.formulas, *plan.formulas])),
                }
            )
        if state["excel_output"]:
            # Charts can request a reported metric or a derived formula.
            metrics = list(
                dict.fromkeys(
                    [
                        *plan.metrics,
                        *(
                            chart.concept
                            for chart in plan.charts
                            if isinstance(chart.concept, Metric)
                        ),
                    ]
                )
            )
            formulas = list(
                dict.fromkeys(
                    [
                        *plan.formulas,
                        *(
                            chart.concept
                            for chart in plan.charts
                            if isinstance(chart.concept, Formula)
                        ),
                    ]
                )
            )
            plan = plan.model_copy(update={"metrics": metrics, "formulas": formulas})
        else:
            plan = plan.model_copy(update={"charts": []})
        question = state["request"].question
        if (
            not gaps
            and not plan.business_queries
            and (filing_requested(question) or requested_years(question))
            and (
                _FILING_NARRATIVE_INTENT.search(question)
                or (
                    filing_requested(question)
                    and not (plan.metrics or plan.formulas)
                    and not _UNSUPPORTED_INTENT.search(question)
                )
            )
        ):
            # A filing-specific narrative request still gets direct retrieval if
            # the planner overlooked the business query.
            plan = plan.model_copy(update={"business_queries": [normalize_query(question)]})
        return {
            "routing": routing,
            "plan": plan,
            "queries": plan.business_queries,
            "planning_gaps": gaps,
            "financial_needed": bool(required_metrics(plan.metrics, plan.formulas)),
        }

    def research_financials(self, state: ResearchState) -> dict:
        """Fetch planned SEC facts and preserve completed companies during a supplemental request."""
        if not state["financial_needed"]:
            return {}
        plan = state["plan"]
        facts, gaps = self.financial.research(
            state["request"],
            required_metrics(plan.metrics, plan.formulas),
            plan.formulas,
            budget=state["budget"],
            refresh=state["financial_refresh"],
        )
        # Preserve completed companies if a supplemental request fails altogether for them.
        returned = {fact.ticker for fact in facts}
        for fact in state["facts"]:
            if fact.ticker not in returned:
                facts.append(fact)
        return {"facts": facts, "financial_gaps": gaps}

    def research_business(self, state: ResearchState) -> dict:
        """Retrieve planned filing or web passages and record attempted queries."""
        if not state["queries"]:
            return {}
        evidence, gaps = self.business.research(
            state["queries"],
            state["request"].as_of,
            state["business_evidence"],
            budget=state["budget"],
            request=state["request"],
            sec=self.financial,
        )
        return {
            "business_evidence": evidence,
            "business_gaps": list(dict.fromkeys([*state["business_gaps"], *gaps])),
            "attempted_queries": [
                *state["attempted_queries"],
                *(normalize_query(q) for q in state["queries"]),
            ],
        }

    def analyze(self, state: ResearchState) -> dict:
        """Compute the requested financial formulas from compatible retrieved facts."""
        if not state["financial_needed"]:
            return {}
        results, gaps = calculate_metrics(state["facts"], state["plan"].formulas)
        return {"calculations": results, "calculation_gaps": gaps}

    def _review_permissions(self, state: ResearchState) -> tuple[bool, bool]:
        """Determine which research tools can perform a supplemental retrieval."""
        can_search = (bool(self.business.api_key) and state["request"].as_of == date.today()) or (
            bool(self.financial.user_agent)
            and (
                filing_requested(state["request"].question)
                or bool(requested_years(state["request"].question))
                or any(filing_requested(query) for query in state["plan"].business_queries)
            )
        )
        return can_search, bool(self.financial.user_agent)

    @staticmethod
    def evidence_ready(state: ResearchState) -> dict:
        """Join research branches and clear stale review guidance after supplemental retrieval."""
        if state["routing"].final_route == "single_call":
            targets = None
            if not (state["financial_gaps"] or state["calculation_gaps"]):
                targets = financial_targets(
                    state["request"], state["plan"], state["facts"], state["calculations"]
                )
            ids, groups = targets or ([], [])
            return {"fast_target_ids": ids, "fast_comparisons": groups}
        if state["review_round"]:
            # Supplemental retrieval has completed. The writer receives the updated
            # evidence and deterministic gaps; the earlier supervisor notes are stale.
            return {
                "review": Review(gaps=[], retry_business_queries=[]),
                "queries": [],
                "financial_needed": False,
                "financial_refresh": False,
            }
        return {}

    def route_review(self, state: ResearchState) -> str:
        """Select supervision only for research that may benefit from an additional review."""
        if state["routing"].final_route == "single_call":
            return "fast" if state["fast_target_ids"] else "replan"
        can_search, can_financial = self._review_permissions(state)
        plan = state["plan"]
        if (
            state["review_round"]
            or state["planning_gaps"]
            or not (can_search or can_financial)
            or _straightforward_financial_question(state)
            or (
                not (plan.metrics or plan.formulas or plan.business_queries)
                and _UNSUPPORTED_INTENT.search(state["request"].question)
            )
        ):
            return "write"
        return "review"

    def review(self, state: ResearchState) -> dict:
        """Assess compact evidence coverage and authorize one bounded supplemental research pass."""
        can_search, can_financial = self._review_permissions(state)
        review_errors = []
        plan = state["plan"]
        try:
            review = self._generate(
                state,
                Review,
                "Evaluate whether evidence and calculations answer the research objectives. "
                "Identify missing dates, unsupported objectives, inconsistent filings and missing data. "
                "If permitted, suggest new supported metrics or formulas when needed, or request one "
                "financial refresh for a recoverable data failure. Suggest at most two new business "
                "queries addressing specific gaps. Do not use web queries to replace verified "
                "numerical inputs. Account for different fiscal year ends. The business passages "
                "are previews of evidence the writer receives in full. Request extra research "
                "only for a concrete coverage gap. Keep gaps concise and avoid writing findings.",
                {
                    **review_payload(state),
                    "attempted_queries": state["attempted_queries"],
                    "more_search_allowed": can_search,
                    "more_financial_research_allowed": can_financial,
                },
            )
        except (ProviderError, BudgetExceeded) as exc:
            review = Review(gaps=[], retry_business_queries=[])
            review_errors.append(f"Completeness review unavailable: {exc}")

        metrics, formulas = plan.metrics, plan.formulas
        refresh = False
        financial_needed = False
        queries = []
        if can_financial:
            metrics = list(dict.fromkeys([*metrics, *review.additional_metrics]))
            formulas = list(dict.fromkeys([*formulas, *review.additional_formulas]))
            refresh = review.retry_financial and bool(required_metrics(metrics, formulas))
            financial_needed = refresh or metrics != plan.metrics or formulas != plan.formulas
        if can_search:
            attempted = {query.casefold() for query in state["attempted_queries"]}
            queries_by_key = {}
            for query in review.retry_business_queries:
                query = normalize_query(query)
                if query and query.casefold() not in attempted:
                    queries_by_key.setdefault(query.casefold(), query)
            queries = list(queries_by_key.values())
        return {
            "review": review,
            "review_errors": [*state["review_errors"], *review_errors],
            "plan": plan.model_copy(update={"metrics": metrics, "formulas": formulas}),
            "queries": queries,
            "review_round": state["review_round"] + 1,
            "financial_needed": financial_needed,
            "financial_refresh": refresh,
        }

    @staticmethod
    def route(state: ResearchState) -> str:
        """Send the workflow to supplemental research or the report writer."""
        return "retry" if state["financial_needed"] or state["queries"] else "write"

    def write_fast(self, state: ResearchState) -> dict:
        """Use one structured selection call, then render verified numbers and comparisons."""
        try:
            selection = self._generate(
                state,
                FinancialAnswerSelection,
                "Select the verified financial evidence IDs that directly answer the question. "
                "Include each requested concept for each requested company and exact fiscal "
                "period. Use the latest available annual period when none is specified, or "
                "the requested sequence of annual periods for trends. Exclude raw calculation "
                "operands unless the user requested those metrics. For a requested comparison "
                "or trend, include one group of evidence IDs per concept, covering the compared "
                "companies or periods. Leave comparisons empty for requests for values alone. "
                "Return only evidence IDs, using the structured schema. Financial prose and "
                "comparison direction will be generated from the verified values.",
                {
                    "request": state["request"].model_dump(mode="json"),
                    "plan": state["plan"].model_dump(mode="json"),
                    "financial_facts": _table(
                        [
                            fact
                            for fact in state["facts"]
                            if fact.metric in state["plan"].metrics and not fact.comparison_only
                        ],
                        ["id", "ticker", "company_name", "metric", "period_end", "value", "unit"],
                    ),
                    "calculations": _table(
                        [
                            calc
                            for calc in state["calculations"]
                            if calc.formula in state["plan"].formulas
                        ],
                        ["id", "ticker", "formula", "period_end", "value", "unit"],
                    ),
                    "companies": {
                        fact.ticker: fact.company_name
                        for fact in state["facts"]
                        if fact.company_name
                    },
                },
            )
            report = render_financial_answer(
                state["request"],
                selection,
                state["fast_target_ids"],
                state["fast_comparisons"],
                evidence_index(state),
            )
            report, issues = check_citations(report, state)
            if issues:
                raise ValueError(
                    "The generated financial statements failed local citation validation."
                )
            return {"report": report, "claim_issues": []}
        except (ProviderError, BudgetExceeded, ValueError) as exc:
            # Keep the retrieved evidence and shared budget for full writing and verification.
            return {
                "routing": state["routing"].model_copy(
                    update={
                        "final_route": "multi_agent",
                        "escalation_reason": f"The single-call answer required full report verification: {exc}",
                    }
                )
            }

    def write(self, state: ResearchState) -> dict:
        """Draft sourced findings and validate their numerical values and evidence references."""
        if state["planning_gaps"] and not (state["facts"] or state["business_evidence"]):
            return {
                "report": ReportDraft(
                    title="Research incomplete",
                    claims=[],
                    limitations=["No usable evidence was retrieved."],
                )
            }
        title = f"Equity research — {', '.join(state['request'].tickers)}"
        try:
            report = self._generate(
                state,
                ReportDraft,
                WRITER_INSTRUCTIONS,
                {**evidence_payload(state), "review_guidance": state["review"].gaps},
            ).model_copy(update={"title": title})
        except (ProviderError, BudgetExceeded) as exc:
            report = ReportDraft(
                title=title, claims=[], limitations=[f"Narrative unavailable: {exc}"]
            )
        report, issues = check_citations(report, state)
        return {"report": report, "claim_issues": issues}

    def _verify_claims(
        self, state: ResearchState, candidates: list[ReportClaim]
    ) -> tuple[set[int], list[ClaimIssue], str | None]:
        """Check candidate claims for semantic support and collect rejected claim reasons."""
        if not candidates:
            return set(), [], None
        index = evidence_index(state)
        claims = []
        all_cited = {}
        for claim_index, claim in enumerate(candidates):
            cited = {identifier: index[identifier] for identifier in claim.evidence_ids}
            for item in list(cited.values()):
                if isinstance(item, Calculation):
                    cited.update(
                        {
                            identifier: index[identifier]
                            for identifier in item.evidence_ids
                            if identifier in index
                        }
                    )
            all_cited.update(cited)
            claims.append({"claim_index": claim_index, **claim.model_dump(mode="json")})
        try:
            verification = self._generate(
                state,
                ClaimReview,
                "Independently inspect the final report. For each zero-based claim_index, check "
                "whether every assertion follows from the evidence IDs cited by that claim and "
                "the cited calculation operands. Check numeric values, units, companies, "
                "metric definitions, period dates, direction of comparisons, and whether "
                "qualitative claims are supported by the passages. Flag exaggerated, contradicted, "
                "unsupported, or ambiguous claims. Return exactly one verdict and an evidence-based "
                "reason per claim. If uncertain, mark supported=false.",
                {
                    "request": state["request"].model_dump(mode="json"),
                    "claims": claims,
                    **compact_evidence(list(all_cited.values())),
                },
            )
        except (ProviderError, BudgetExceeded) as exc:
            return set(), [], f"Claim verification unavailable: {exc}"
        counts = Counter(verdict.claim_index for verdict in verification.verdicts)
        approved = {
            verdict.claim_index
            for verdict in verification.verdicts
            if verdict.supported
            and verdict.reason.strip()
            and counts[verdict.claim_index] == 1
            and verdict.claim_index < len(candidates)
        }
        verdicts = {verdict.claim_index: verdict for verdict in verification.verdicts}
        issues = [
            ClaimIssue(
                claim=claim,
                kind="semantic",
                reason=verdicts[i].reason
                if counts[i] == 1 and verdicts[i].reason.strip()
                else "No unique evidence-based support verdict was returned.",
            )
            for i, claim in enumerate(candidates)
            if i not in approved
        ]
        return approved, issues, None

    def verify(self, state: ResearchState) -> dict:
        """Retain supported draft claims and accumulate issues for targeted correction."""
        report = state["report"]
        if not report.claims:
            return {}
        approved, issues, error = self._verify_claims(state, report.claims)
        report = report.model_copy(
            update={"claims": [claim for i, claim in enumerate(report.claims) if i in approved]}
        )
        if error:
            # The semantic verifier failed rather than identifying a correctable claim.
            return {"report": append_limitations(report, error), "claim_issues": []}
        all_issues = [*state["claim_issues"], *issues]
        return {
            "report": claim_issue_limitations(report, all_issues),
            "claim_issues": all_issues,
        }

    @staticmethod
    def route_after_verification(state: ResearchState) -> str:
        """Select claim correction, optional Excel export or completion."""
        if state["claim_issues"] and (state["facts"] or state["business_evidence"]):
            return "repair"
        return "excel" if state["excel_output"] else "finish"

    def repair(self, state: ResearchState) -> dict:
        """One targeted rewrite of rejected claims, followed by both validation stages."""
        issues = state["claim_issues"]
        report = state["report"]
        try:
            repair = self._generate(
                state,
                ClaimRepair,
                "Correct only the rejected claims using the retrieved evidence. Return at most "
                "one replacement per issue_index; omit issues that cannot be supported. Do not "
                "repeat approved claims or invent quantities. Put exact evidence IDs in the "
                "structured evidence_ids field, and keep citation markup out of claim text. "
                "Use ISO period dates and identify the relevant companies and units.",
                {
                    "request": state["request"].model_dump(mode="json"),
                    "rejected_claims": [
                        {"issue_index": i, **issue.model_dump(mode="json")}
                        for i, issue in enumerate(issues)
                    ],
                    "approved_claims": [claim.model_dump(mode="json") for claim in report.claims],
                    **compact_evidence(
                        [*state["facts"], *state["calculations"], *state["business_evidence"]]
                    ),
                },
            )
        except (ProviderError, BudgetExceeded) as exc:
            return {"report": append_limitations(report, f"Claim correction unavailable: {exc}")}

        counts = Counter(item.issue_index for item in repair.replacements)
        candidates: list[ReportClaim] = []
        original_indices = []
        for item in repair.replacements:
            if item.issue_index >= len(issues) or counts[item.issue_index] != 1:
                continue
            draft = ReportDraft(title=report.title, claims=[item.claim], limitations=[])
            filtered, _ = check_citations(draft, state)
            if filtered.claims:
                candidates.append(filtered.claims[0])
                original_indices.append(item.issue_index)
        approved, _, error = self._verify_claims(state, candidates)
        recovered = {original_indices[i] for i in approved}
        claims = list(report.claims)
        for i, claim in enumerate(candidates):
            if i in approved and claim not in claims:
                claims.append(claim)
        remaining = [issue for i, issue in enumerate(issues) if i not in recovered]
        report = claim_issue_limitations(report.model_copy(update={"claims": claims}), remaining)
        if error:
            report = append_limitations(report, f"Claim correction failed: {error}")
        return {"report": report, "claim_issues": remaining}

    def export_workbook(self, state: ResearchState) -> dict:
        """Create the requested workbook and retain research results when export fails."""
        try:
            artifact, gaps = export_excel(
                self._result(state, state["budget"].calls),
                state["excel_output"],
                state["budget"],
            )
        except (ExcelExportError, BudgetExceeded) as exc:
            return {"excel_gaps": [f"Excel export unavailable: {exc}"]}
        return {"excel_artifact": artifact, "excel_gaps": gaps}

    def run(
        self,
        request: ResearchRequest,
        *,
        excel_output: Path | None = None,
        architecture: Architecture = "workflow",
        tracer: ResearchTrace | None = None,
    ) -> ResearchResult:
        """Validate the request, initialize the budget, execute the graph and return the research result."""
        symbols = list(dict.fromkeys(symbol.strip().upper() for symbol in request.tickers))
        if any(not symbol for symbol in symbols):
            raise ValueError("Ticker symbols must not be empty.")
        if request.as_of > date.today():
            raise ValueError("The research date must not be in the future.")
        if architecture not in {"workflow", "hybrid"}:
            raise ValueError("Research architecture must be workflow or hybrid.")
        request = request.model_copy(update={"tickers": symbols})
        if excel_output is None and excel_requested(request.question):
            excel_output = default_excel_path()
        if excel_output is not None:
            excel_output = Path(excel_output)
            if excel_output.suffix.lower() != ".xlsx":
                raise ValueError("Excel output requires an .xlsx file path.")
        calls: list[ModelCall] = getattr(self.provider, "calls", [])
        call_start = len(calls)
        tracer = tracer or ResearchTrace.from_environment()
        budget = RunBudget(self.settings.max_run_seconds, self.settings.max_run_tokens, tracer)
        initial_state = {
            "request": request,
            "architecture": architecture,
            "fast_target_ids": [],
            "fast_comparisons": [],
            "budget": budget,
            "facts": [],
            "business_evidence": [],
            "calculations": [],
            "review": Review(gaps=[], retry_business_queries=[]),
            "planning_gaps": [],
            "financial_gaps": [],
            "business_gaps": [],
            "calculation_gaps": [],
            "review_errors": [],
            "claim_issues": [],
            "trace": [],
            "queries": [],
            "attempted_queries": [],
            "review_round": 0,
            "financial_needed": False,
            "financial_refresh": False,
            "excel_output": excel_output,
            "excel_artifact": None,
            "excel_gaps": [],
        }
        try:
            # We emit explicit, sanitized spans for the graph and external calls.
            # Suppress automatic LangGraph traces to avoid duplicate root traces.
            with (
                tracer.span(
                    "equity_research",
                    inputs={
                        "request": request,
                        "excel_requested": excel_output is not None,
                        "architecture": architecture,
                    },
                ) as root,
                tracing_context(enabled=False),
            ):
                state = self.graph.invoke(initial_state, config={"recursion_limit": 24})
                result = self._result(
                    state,
                    budget.calls
                    if isinstance(self.provider, LiteLLMProvider)
                    else calls[call_start:],
                )
                root.finish(
                    {
                        "report": result.report,
                        "routing": result.routing,
                        "limitations": result.limitations,
                        "financial_fact_count": len(result.facts),
                        "calculation_count": len(result.calculations),
                        "business_evidence_count": len(result.business_evidence),
                        "excel_chart_count": len(result.excel_artifact.chart_sheets)
                        if result.excel_artifact
                        else 0,
                    }
                )
        finally:
            tracer.flush()
        return result.model_copy(
            update={
                "langsmith_trace_id": tracer.trace_id,
                "tracing_warnings": tracer.warnings,
            }
        )

    @staticmethod
    def _result(state: ResearchState, model_calls: list[ModelCall]) -> ResearchResult:
        """Assemble graph evidence, findings, limitations and usage into the public result."""
        return ResearchResult(
            request=state["request"],
            plan=state["plan"],
            facts=state["facts"],
            business_evidence=state["business_evidence"],
            calculations=state["calculations"],
            report=state["report"],
            trace=state["trace"],
            model_calls=model_calls,
            excel_artifact=state["excel_artifact"],
            routing=state["routing"],
            limitations=list(
                dict.fromkeys(
                    [
                        *known_gaps(state),
                        *state["report"].limitations,
                    ]
                )
            ),
        )
