from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Schema(BaseModel):
    # Shared Pydantic base that rejects unexpected fields in structured research data.
    model_config = ConfigDict(extra="forbid")


class Metric(StrEnum):
    # Supported annual financial statement metrics.
    REVENUE = "revenue"
    GROSS_PROFIT = "gross_profit"
    OPERATING_INCOME = "operating_income"
    NET_INCOME = "net_income"
    OPERATING_CASH_FLOW = "operating_cash_flow"
    CAPITAL_EXPENDITURE = "capital_expenditure"


class Formula(StrEnum):
    # Supported deterministic financial calculations.
    REVENUE_GROWTH = "revenue_growth"
    GROSS_MARGIN = "gross_margin"
    OPERATING_MARGIN = "operating_margin"
    NET_MARGIN = "net_margin"
    FREE_CASH_FLOW = "free_cash_flow"
    FREE_CASH_FLOW_MARGIN = "free_cash_flow_margin"


class ResearchRequest(Schema):
    # User question, selected tickers, date cutoff and number of annual periods.
    question: str = Field(min_length=1, max_length=2000)
    tickers: list[str] = Field(min_length=1, max_length=3)
    as_of: date = Field(default_factory=date.today)
    annual_periods: int = Field(default=3, ge=2, le=5)


class ChartSpec(Schema):
    # Requested financial concept and native Excel chart type.
    concept: Metric | Formula
    chart_type: Literal["line", "column", "bar"] = "line"


class ResearchPlan(Schema):
    # Planner-selected objectives, metrics, formulas, business queries and charts.
    objectives: list[str] = Field(min_length=1, max_length=6)
    metrics: list[Metric] = Field(max_length=len(Metric))
    formulas: list[Formula] = Field(max_length=len(Formula))
    business_queries: list[str] = Field(max_length=3)
    charts: list[ChartSpec] = Field(default_factory=list, max_length=12)


class FinancialFact(Schema):
    # A sourced and dated financial statement observation for a specific company.
    id: str
    ticker: str
    metric: Metric
    value: Decimal
    unit: str
    period_start: date
    period_end: date
    filed: date
    accession: str
    taxonomy_tag: str
    source_url: str
    retrieved_at: datetime
    comparison_only: bool = False
    company_name: str | None = None


class BusinessEvidence(Schema):
    # A retrieved narrative passage with its URL, dates and optional filing metadata.
    id: str
    title: str
    source_url: str
    excerpt: str
    retrieved_at: datetime
    published_at: date | None = None
    queries: list[str] = Field(default_factory=list)
    relevance_score: float | None = None
    excerpt_kind: str = "page_passage"
    ticker: str | None = None
    company_name: str | None = None
    filing_period_end: date | None = None
    filing_accession: str | None = None


class Calculation(Schema):
    # A derived financial value linked to the exact input fact IDs.
    id: str
    ticker: str
    formula: Formula
    expression: str
    value: Decimal
    unit: str
    period_end: date
    evidence_ids: list[str] = Field(min_length=1)


class Review(Schema):
    # Supervisor coverage gaps and bounded supplemental research requests.
    gaps: list[str] = Field(max_length=8)
    retry_business_queries: list[str] = Field(max_length=2)
    additional_metrics: list[Metric] = Field(default_factory=list, max_length=len(Metric))
    additional_formulas: list[Formula] = Field(default_factory=list, max_length=len(Formula))
    retry_financial: bool = False


class ReportClaim(Schema):
    # A narrative assertion and the evidence IDs cited to support it.
    text: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1, max_length=8)


class ReportDraft(Schema):
    # The structured research narrative and its coverage limitations.
    title: str
    claims: list[ReportClaim] = Field(max_length=12)
    limitations: list[str] = Field(max_length=12)


class ClaimIssue(Schema):
    # A rejected draft claim and its validation failure reason.
    claim: ReportClaim
    kind: Literal["unknown_reference", "unsupported_number", "semantic"]
    reason: str


class ClaimReplacement(Schema):
    # A corrected claim associated with a specific rejected issue.
    issue_index: int = Field(ge=0)
    claim: ReportClaim


class ClaimRepair(Schema):
    # The bounded set of replacement claims proposed by the correction model.
    replacements: list[ClaimReplacement] = Field(max_length=12)


class ClaimVerdict(Schema):
    # Semantic verification decision for an indexed narrative claim.
    claim_index: int = Field(ge=0)
    supported: bool
    reason: str


class ClaimReview(Schema):
    # The verifier's structured decisions about candidate claims.
    verdicts: list[ClaimVerdict] = Field(max_length=12)


class StepTrace(Schema):
    # The elapsed time of a completed workflow step.
    step: str
    latency_ms: float


class ModelCall(Schema):
    # Model invocation statistics, token counts, cost and any provider error.
    model: str
    schema_name: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: float
    cost_usd: float | None = None
    error: str | None = None


class ExcelArtifact(Schema):
    # The exported workbook path and names of its native chart sheets.
    path: str
    chart_sheets: list[str]


class RoutingDecision(Schema):
    # Records the initial route and any evidence or answer-based escalation.
    initial_route: Literal["single_call", "multi_agent"]
    final_route: Literal["single_call", "multi_agent"]
    reason: str
    escalation_reason: str | None = None


class FinancialComparison(Schema):
    # Identifies the verified values to compare across companies or periods.
    evidence_ids: list[str] = Field(min_length=2, max_length=5)


class FinancialAnswerSelection(Schema):
    # A one-call selection of financial rows and comparison groups, without factual prose.
    evidence_ids: list[str] = Field(min_length=1, max_length=12)
    comparisons: list[FinancialComparison] = Field(default_factory=list, max_length=6)


class ResearchResult(Schema):
    # The complete research output, evidence, calculations, usage and trace metadata.
    request: ResearchRequest
    plan: ResearchPlan
    facts: list[FinancialFact]
    business_evidence: list[BusinessEvidence]
    calculations: list[Calculation]
    report: ReportDraft
    trace: list[StepTrace]
    model_calls: list[ModelCall]
    limitations: list[str]
    excel_artifact: ExcelArtifact | None = None
    langsmith_trace_id: str | None = None
    tracing_warnings: list[str] = Field(default_factory=list)
    routing: RoutingDecision | None = None
