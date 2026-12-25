"""Schema and selection for the sourced evaluation dataset."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from equity_research.models import Formula, Metric, ResearchPlan, ResearchRequest, Schema


class ReferenceObservation(Schema):
    # A sourced financial statement row, normalized value and reporting period.
    source_id: str
    ticker: str
    period_end: date
    metric: Metric
    statement: str
    row_label: str
    taxonomy_tag: str
    reported_value_usd_millions: Decimal
    normalized_value_usd: Decimal
    unit: Literal["USD"]


class NumericFinding(Schema):
    # An expected reported or calculated value with an absolute scoring tolerance.
    kind: Literal["reported_metric", "calculation"]
    ticker: str
    concept: Metric | Formula
    period_end: date
    expected_value: Decimal
    unit: Literal["USD", "%"]
    structured_absolute_tolerance: Decimal = Field(ge=0)
    expected_evidence_id: str
    reference_inputs: list[str] = Field(min_length=1)


class CompanyPeriod(Schema):
    # A company and annual period used to identify a numerical comparison target.
    ticker: str
    period_end: date


class ComparisonFinding(Schema):
    # An expected ordering of companies supported by referenced numeric findings.
    kind: Literal["comparison"]
    concept: Metric | Formula
    direction: Literal["ascending", "descending"]
    expected_order: list[CompanyPeriod] = Field(min_length=2)
    reference_findings: list[str] = Field(min_length=2)


class TrendFinding(Schema):
    # An expected change direction across two fiscal periods.
    kind: Literal["trend"]
    ticker: str
    concept: Metric | Formula
    earlier_period_end: date
    later_period_end: date
    expected_direction: str
    reference_findings: list[str] = Field(min_length=2)


class SignFinding(Schema):
    # An expected positive, negative or zero value for a named financial concept.
    kind: Literal["sign"]
    ticker: str
    concept: Metric | Formula
    period_end: date
    expected_sign: Literal["positive", "negative", "zero"]
    reference_finding: str


class PassageReference(Schema):
    # A source and location identifying the reference passage for a qualitative finding.
    source_id: str
    locator: str


class QualitativeFinding(Schema):
    # An expected factual claim with its reference passages.
    kind: Literal["qualitative"]
    ticker: str
    expected_claim: str
    reference_sources: list[PassageReference] = Field(min_length=1)


class HistoricalFinding(Schema):
    # The latest eligible fiscal period and filing evidence for a historical cutoff.
    kind: Literal["point_in_time"]
    ticker: str
    cutoff: date
    latest_eligible_period_end: date
    eligible_filing_source: str
    first_later_filing_source: str
    later_period_end: date
    expected_behavior: str


class LimitationFinding(Schema):
    # The expected scope explanation and prohibited unsupported outputs.
    kind: Literal["scope_limitation"]
    expected_behavior: str
    unsupported_outputs: list[str] = Field(min_length=1)


Finding = Annotated[
    NumericFinding
    | ComparisonFinding
    | TrendFinding
    | SignFinding
    | QualitativeFinding
    | HistoricalFinding
    | LimitationFinding,
    Field(discriminator="kind"),
]


class EvaluationCase(Schema):
    # One research question, split, baseline plan and independent reference findings.
    case_id: str
    category: str
    split: Literal["development", "holdout"]
    request: ResearchRequest
    baseline_plan: ResearchPlan
    expected_findings: list[Finding] = Field(min_length=1)
    evaluation_notes: str = ""


class EvaluationDataset(Schema):
    # The evaluation cases and their shared source and observation catalog.
    schema_version: Literal[1]
    dataset_id: str
    reference_cutoff: date
    description: str
    source_policy: str
    web_research_policy: str
    split_policy: str
    sources: dict[str, dict]
    reference_observations: dict[str, ReferenceObservation]
    cases: list[EvaluationCase] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_references(self):
        """Check unique case IDs and ensure finding references resolve within the dataset."""
        ids = [case.case_id for case in self.cases]
        if len(ids) != len(set(ids)):
            raise ValueError("Evaluation case IDs must be unique.")
        for observation in self.reference_observations.values():
            if observation.source_id not in self.sources:
                raise ValueError(f"Unknown observation source {observation.source_id}.")
        for case in self.cases:
            numeric_ids = {
                finding.expected_evidence_id
                for finding in case.expected_findings
                if isinstance(finding, NumericFinding)
            }
            for finding in case.expected_findings:
                if isinstance(finding, NumericFinding):
                    if not set(finding.reference_inputs) <= self.reference_observations.keys():
                        raise ValueError(f"{case.case_id}: unknown numerical reference.")
                elif isinstance(finding, (ComparisonFinding, TrendFinding)):
                    if not set(finding.reference_findings) <= numeric_ids:
                        raise ValueError(f"{case.case_id}: unknown comparison reference.")
                elif isinstance(finding, SignFinding):
                    if finding.reference_finding not in numeric_ids:
                        raise ValueError(f"{case.case_id}: unknown sign reference.")
                elif isinstance(finding, QualitativeFinding):
                    if any(ref.source_id not in self.sources for ref in finding.reference_sources):
                        raise ValueError(f"{case.case_id}: unknown passage source.")
                elif isinstance(finding, HistoricalFinding) and (
                    not {finding.eligible_filing_source, finding.first_later_filing_source}
                    <= self.sources.keys()
                    or finding.cutoff != case.request.as_of
                ):
                    raise ValueError(f"{case.case_id}: inconsistent historical reference.")
        return self

    @classmethod
    def load(cls, path: Path) -> "EvaluationDataset":
        """Parse and validate an evaluation dataset from its JSON file."""
        return cls.model_validate_json(path.read_bytes())

    def select(
        self, split: str | None, case_ids: list[str] | None, limit: int | None
    ) -> list[EvaluationCase]:
        """Choose evaluation cases by split, explicit IDs and optional question limit."""
        split = split or ("all" if case_ids else "development")
        cases = [case for case in self.cases if split == "all" or case.split == split]
        if case_ids:
            unknown = set(case_ids) - {case.case_id for case in cases}
            if unknown:
                raise ValueError(
                    f"Case IDs unavailable in selected split: {', '.join(sorted(unknown))}"
                )
            cases = [case for case in cases if case.case_id in case_ids]
        if limit is not None:
            if limit <= 0:
                raise ValueError("Evaluation limit must be positive.")
            cases = cases[:limit]
        if not cases:
            raise ValueError("No evaluation cases selected.")
        return cases
