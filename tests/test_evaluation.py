import json
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from equity_research import evaluation
from equity_research.calculations import calculate_metrics
from equity_research.config import Settings
from equity_research.evaluation_data import EvaluationDataset, NumericFinding
from equity_research.evaluation_scoring import deterministic_scores, semantic_scores
from equity_research.models import FinancialFact, ReportDraft, ResearchResult
from equity_research.providers import LiteLLMProvider
from equity_research.runtime import RunBudget

DATASET_PATH = Path(__file__).resolve().parents[1] / "evaluations" / "initial_cases.json"


@pytest.fixture
def dataset():
    return EvaluationDataset.load(DATASET_PATH)


def reference_result(dataset, case):
    """Construct offline financial evidence from the independently sourced reference rows."""
    facts = {}
    refs = dataset.reference_observations
    for finding in case.expected_findings:
        if not isinstance(finding, NumericFinding):
            continue
        for key in finding.reference_inputs:
            ref = refs[key]
            source = dataset.sources[ref.source_id]
            previous_ends = [
                obs.period_end
                for obs in refs.values()
                if obs.ticker == ref.ticker and 350 <= (ref.period_end - obs.period_end).days <= 380
            ]
            start = (
                max(previous_ends) + timedelta(days=1)
                if previous_ends
                else (ref.period_end - timedelta(days=364))
            )
            identifier = f"F-{ref.ticker}-{ref.metric.value}-{ref.period_end}"
            facts[identifier] = FinancialFact(
                id=identifier,
                ticker=ref.ticker,
                metric=ref.metric,
                value=ref.normalized_value_usd,
                unit=ref.unit,
                period_start=start,
                period_end=ref.period_end,
                filed=date.fromisoformat(source["filing_date"]),
                accession=source["accession"],
                source_url=source["filing_index_url"],
                taxonomy_tag=ref.taxonomy_tag,
                retrieved_at=datetime.now(UTC),
            )
    calculations, _ = calculate_metrics(list(facts.values()), case.baseline_plan.formulas)
    return ResearchResult(
        request=case.request,
        plan=case.baseline_plan,
        facts=list(facts.values()),
        calculations=calculations,
        business_evidence=[],
        report=ReportDraft(title="Offline reference", claims=[], limitations=[]),
        trace=[],
        model_calls=[],
        limitations=[],
    )


def test_reference_numeric_and_historical_checks(dataset):
    assert len(dataset.cases) == 30
    assert len(dataset.select("development", None, None)) == 10
    assert len(dataset.select("holdout", None, None)) == 20
    assert sum(len(case.expected_findings) for case in dataset.cases) == 87
    for case in dataset.cases:
        result = reference_result(dataset, case)
        scores = deterministic_scores(case, dataset, result)
        for finding in scores["findings"]:
            if finding["kind"] in {"reported_metric", "calculation", "point_in_time"}:
                assert finding["correct"], (case.case_id, finding)


def test_bad_operand_blocks_calculation_and_comparison(dataset):
    case = dataset.select(None, ["C01"], None)[0]
    result = reference_result(dataset, case)
    fact = result.facts[0]
    result.facts[0] = fact.model_copy(update={"value": fact.value + 1000})
    scores = deterministic_scores(case, dataset, result)
    assert scores["findings"][0]["correct"] is False
    assert scores["findings"][1]["correct"] is True
    assert scores["findings"][2]["correct"] is False


def test_live_c01_comparison_dates_names_and_claim_attribution(dataset):
    from equity_research.claims import check_citations
    from equity_research.models import ReportClaim

    case = dataset.select(None, ["C01"], None)[0]
    result = reference_result(dataset, case)
    names = {"NVDA": "NVIDIA Corporation", "AMD": "Advanced Micro Devices, Inc."}
    facts = [f.model_copy(update={"company_name": names[f.ticker]}) for f in result.facts]
    ids = [calc.id for calc in result.calculations]
    text = (
        "NVIDIA's GAAP operating margin for the year ended January 25, 2026 was 60.381684%; "
        "AMD's GAAP operating margin for the year ended 27 December 2025 was 10.664280%. "
        "NVIDIA's margin was higher."
    )
    inline = f" [{'; '.join(ids)}]"
    swapped = text.replace("60.381684%", "10.664280%").replace(
        "10.664280%. NVIDIA", "60.381684%. NVIDIA"
    )
    report = ReportDraft(
        title="Comparison",
        limitations=[],
        claims=[
            ReportClaim(text=text + inline, evidence_ids=ids),
            ReportClaim(text=swapped, evidence_ids=ids),
            ReportClaim(
                text=text.replace("January 25, 2026", "January 24, 2026"), evidence_ids=ids
            ),
            ReportClaim(text=text + " [B-0123456789abcdef]", evidence_ids=ids),
        ],
    )
    filtered, issues = check_citations(
        report,
        {
            "request": case.request,
            "facts": facts,
            "calculations": result.calculations,
            "business_evidence": [],
        },
    )
    assert [claim.text for claim in filtered.claims] == [text]
    assert [issue.kind for issue in issues] == [
        "unsupported_number",
        "unsupported_number",
        "unknown_reference",
    ]


def test_live_q01_inline_business_id_is_not_a_financial_quantity(dataset):
    from equity_research.claims import check_citations
    from equity_research.models import BusinessEvidence, ReportClaim

    case = dataset.select(None, ["Q01"], None)[0]
    key = "B-1ffde7e9ffe105a9"
    text = "NVIDIA includes networking, storage and software in its integrated computing platform."
    source = BusinessEvidence(
        id=key,
        title="NVIDIA 10-K",
        source_url="https://www.sec.gov/Archives/edgar/data/1045810/report.htm",
        excerpt=text,
        retrieved_at=datetime.now(UTC),
        excerpt_kind="sec_filing_passage",
        company_name="NVIDIA Corporation",
        ticker="NVDA",
    )
    report = ReportDraft(
        title="Strategy",
        limitations=[],
        claims=[
            ReportClaim(
                text=f"The Form 10-K describes the platform. {text} [{key}]", evidence_ids=[key]
            ),
            ReportClaim(text=f"{text} ({key})", evidence_ids=[key]),
            ReportClaim(text="Networking revenue grew 9999%.", evidence_ids=[key]),
        ],
    )
    filtered, issues = check_citations(
        report,
        {
            "facts": [],
            "calculations": [],
            "business_evidence": [source],
            "request": case.request,
        },
    )
    assert len(filtered.claims) == 2
    assert all(key not in claim.text for claim in filtered.claims)
    assert len(issues) == 1 and issues[0].kind == "unsupported_number"


def test_original_filing_can_support_reported_segment_numbers():
    from equity_research.claims import check_citations
    from equity_research.models import BusinessEvidence, ReportClaim

    text = "NVIDIA Data Center revenue was $10 billion."
    primary = BusinessEvidence(
        id="B-0123456789abcdef",
        title="Filing fixture",
        source_url="https://www.sec.gov/Archives/edgar/data/1045810/000104581026000001/nvda.htm",
        excerpt=text,
        retrieved_at=datetime.now(UTC),
        excerpt_kind="sec_filing_passage",
        ticker="NVDA",
        company_name="NVIDIA Corporation",
        filing_accession="0001045810-26-000001",
    )
    secondary = primary.model_copy(
        update={
            "id": "B-fedcba9876543210",
            "excerpt_kind": "page_passage",
            "source_url": "https://example.com/news",
            "filing_accession": None,
        }
    )
    report = ReportDraft(
        title="Segments",
        limitations=[],
        claims=[
            ReportClaim(text=text, evidence_ids=[primary.id]),
            ReportClaim(text=text, evidence_ids=[secondary.id]),
            ReportClaim(text=text.replace("$10", "$999"), evidence_ids=[primary.id]),
        ],
    )
    filtered, issues = check_citations(
        report,
        {
            "facts": [],
            "calculations": [],
            "business_evidence": [primary, secondary],
        },
    )
    assert len(filtered.claims) == 1 and filtered.claims[0].evidence_ids == [primary.id]
    assert len(issues) == 2


def _completion(result):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)))],
        usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50),
        _hidden_params={"response_cost": 0.001},
    )


def test_incomplete_judge_does_not_credit_pending_finding(dataset):
    case = dataset.select(None, ["C01"], None)[0]
    result = reference_result(dataset, case)
    scores = deterministic_scores(case, dataset, result)
    provider = LiteLLMProvider(
        Settings(),
        completion=lambda **_: _completion({"findings": [], "claims": [], "limitations": []}),
    )
    with pytest.raises(ValueError, match="missing, duplicate or unexpected"):
        semantic_scores(case, dataset, result, scores, provider, RunBudget(30, 100000))
    assert scores["findings"][2]["correct"] is None


def test_scope_finding_requires_a_supported_explanation(dataset):
    case = dataset.select(None, ["U01"], None)[0]
    result = reference_result(dataset, case).model_copy(
        update={"limitations": ["Historical stock-price data is unavailable."]}
    )
    scores = deterministic_scores(case, dataset, result)

    def completion(**kwargs):
        return _completion(
            {
                "findings": [
                    {
                        "finding_index": 0,
                        "correct": True,
                        "reason": "Limitation stated.",
                        "limitation_indices": [0],
                    }
                ],
                "claims": [],
                "limitations": [
                    {"index": 0, "supported": True, "reason": "Outside tool coverage."}
                ],
            }
        )

    provider = LiteLLMProvider(Settings(), completion=completion)
    semantic_scores(case, dataset, result, scores, provider, RunBudget(30, 100000))
    assert scores["findings"][0]["correct"] is True
    assert scores["limitations"][0]["supported"] is True


def test_no_judge_preserves_unknown_semantic_accuracy(dataset):
    case = dataset.select(None, ["C01"], None)[0]
    result = reference_result(dataset, case)
    grade = evaluation._grade(case, dataset, {"result": result.model_dump(mode="json")}, None)
    assert grade["correct_findings"] == grade["graded_findings"] == 2
    assert grade["finding_accuracy"] is None
    assert grade["question_passed"] is None
    assert grade["judge_usage"]["model_calls"] == 0


def test_grade_retries_invalid_judge_indices_without_research(dataset, monkeypatch):
    case = dataset.select(None, ["C01"], None)[0]
    result = reference_result(dataset, case)
    attempts = []

    def completion(**kwargs):
        instructions = kwargs["messages"][0]["content"]
        attempts.append(instructions)
        if len(attempts) == 1:
            return _completion({"findings": [], "claims": [], "limitations": []})
        assert "Exact output indices: findings=[2], claims=[], limitations=[]" in instructions
        return _completion(
            {
                "findings": [{"finding_index": 2, "correct": False, "reason": "No narrative."}],
                "claims": [],
                "limitations": [],
            }
        )

    monkeypatch.setattr(
        evaluation,
        "LiteLLMProvider",
        lambda settings: LiteLLMProvider(settings, completion=completion),
    )
    grade = evaluation._grade(case, dataset, {"result": result.model_dump(mode="json")}, Settings())
    assert grade["judge_error"] is None
    assert len(grade["judge_retry_errors"]) == 1
    assert grade["judge_usage"]["model_calls"] == 2
    assert grade["finding_accuracy"] == 2 / 3


def test_runner_checkpoints_and_resumes_both_architectures(dataset, tmp_path, monkeypatch):
    case = dataset.select(None, ["C01"], None)[0]
    reference = reference_result(dataset, case)
    requests = []

    class OfflineSEC:
        def __init__(self, client, user_agent):
            self.user_agent = user_agent

        def research(self, request, metrics, formulas, **kwargs):
            requests.append(request.question)
            return reference.facts, []

    def completion(**kwargs):
        instructions = kwargs["messages"][0]["content"]
        payload = json.loads(kwargs["messages"][1]["content"])
        if '"title": "ResearchPlan"' in instructions:
            assert "expected_findings" not in payload
            response = case.baseline_plan.model_dump(mode="json")
        elif '"title": "Review"' in instructions:
            response = {"gaps": [], "retry_business_queries": []}
        elif '"title": "ClaimReview"' in instructions:
            response = {
                "verdicts": [
                    {"claim_index": claim["claim_index"], "supported": True, "reason": "Correct."}
                    for claim in payload["claims"]
                ]
            }
        elif '"title": "EvaluationJudgment"' in instructions:
            response = {
                "findings": [
                    {
                        "finding_index": f["finding_index"],
                        "correct": True,
                        "claim_indices": [0],
                        "reason": "Supported comparison.",
                    }
                    for f in payload["expected_findings"]
                ],
                "claims": [{"index": 0, "supported": True, "reason": "Correct."}],
                "limitations": [
                    {"index": lim["index"], "supported": True, "reason": "Valid limitation."}
                    for lim in payload["limitations"]
                ],
            }
        else:
            assert "expected_findings" not in payload
            response = {
                "title": "Comparison",
                "claims": [
                    {
                        "text": "NVDA had a higher operating margin than AMD.",
                        "evidence_ids": [calc.id for calc in reference.calculations],
                    }
                ],
                "limitations": [],
            }
        return _completion(response)

    monkeypatch.setattr(evaluation, "SECResearcher", OfflineSEC)
    monkeypatch.setattr(
        evaluation,
        "LiteLLMProvider",
        lambda settings: LiteLLMProvider(settings, completion=completion),
    )
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    settings = Settings(sec_user_agent="Offline test")
    output = tmp_path / "run.json"
    kwargs = {"dataset_hash": sha256(DATASET_PATH.read_bytes()).hexdigest(), "output": output}
    grade = evaluation._grade

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(evaluation, "_grade", interrupt)
    with pytest.raises(KeyboardInterrupt):
        evaluation.run_evaluation(dataset, [case], settings, settings, **kwargs)
    checkpoint = json.loads(output.read_text())
    assert "research" in checkpoint["cases"][0]["workflow"]
    assert "grade" not in checkpoint["cases"][0]["workflow"]
    monkeypatch.setattr(evaluation, "_grade", grade)
    report = evaluation.run_evaluation(dataset, [case], settings, settings, resume=True, **kwargs)
    assert len(requests) == 2  # resumed workflow scores without repeating research
    for mode in evaluation.ARCHITECTURES:
        summary = report["summary"][mode]
        assert summary["finding_accuracy"] == 1
        assert summary["claim_support"] == 1
        assert summary["question_accuracy"] == 1
        assert summary["judge_usage"]["model_calls"] == 1
        assert summary["research_usage"]["cost_usd"] > 0
    workflow = report["summary"]["workflow"]["research_usage"]["model_calls"]
    baseline = report["summary"]["single_agent"]["research_usage"]["model_calls"]
    assert workflow > baseline == 1
    assert (
        evaluation.run_evaluation(dataset, [case], settings, settings, resume=True, **kwargs)
        == report
    )
    assert len(requests) == 2


def test_evaluator_supports_hybrid_route_without_reference_plan(dataset, tmp_path, monkeypatch):
    case = dataset.select(None, ["C01"], None)[0]
    reference = reference_result(dataset, case)
    names = {"NVDA": "NVIDIA Corporation", "AMD": "Advanced Micro Devices Inc"}
    facts = [
        fact.model_copy(update={"company_name": names[fact.ticker]}) for fact in reference.facts
    ]
    ids = [calc.id for calc in reference.calculations]

    class OfflineSEC:
        def __init__(self, client, user_agent):
            self.user_agent = user_agent

        def research(self, request, metrics, formulas, **kwargs):
            assert formulas == [case.baseline_plan.formulas[0]]
            return facts, []

    def completion(**kwargs):
        instructions = kwargs["messages"][0]["content"]
        payload = json.loads(kwargs["messages"][1]["content"])
        if '"title": "FinancialAnswerSelection"' in instructions:
            assert "expected_findings" not in payload
            response = {"evidence_ids": ids, "comparisons": [{"evidence_ids": ids}]}
        else:
            assert '"title": "EvaluationJudgment"' in instructions
            response = {
                "findings": [
                    {
                        "finding_index": finding["finding_index"],
                        "correct": True,
                        "claim_indices": [2],
                        "reason": "Correct comparison.",
                    }
                    for finding in payload["expected_findings"]
                ],
                "claims": [
                    {"index": claim["index"], "supported": True, "reason": "Supported."}
                    for claim in payload["claims"]
                ],
                "limitations": [
                    {"index": gap["index"], "supported": True, "reason": "Valid."}
                    for gap in payload["limitations"]
                ],
            }
        return _completion(response)

    monkeypatch.setattr(evaluation, "SECResearcher", OfflineSEC)
    monkeypatch.setattr(
        evaluation,
        "LiteLLMProvider",
        lambda settings: LiteLLMProvider(settings, completion=completion),
    )
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    settings = Settings(sec_user_agent="Offline test")
    report = evaluation.run_evaluation(
        dataset,
        [case],
        settings,
        settings,
        dataset_hash=sha256(DATASET_PATH.read_bytes()).hexdigest(),
        output=tmp_path / "hybrid.json",
        architectures=("hybrid",),
    )
    assert set(report["summary"]) == {"hybrid"}
    assert report["summary"]["hybrid"]["finding_accuracy"] == 1
    assert report["summary"]["hybrid"]["research_usage"]["model_calls"] == 1
    assert report["summary"]["hybrid"]["routing"]["final_routes"] == {"single_call": 1}
