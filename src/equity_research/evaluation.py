"""Run and checkpoint the real-world architecture evaluation."""

import json
import os
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Lock

import httpx
from langsmith import tracing_context

from equity_research.benchmark import run_baseline
from equity_research.business import BusinessResearcher
from equity_research.config import Settings
from equity_research.evaluation_data import EvaluationCase, EvaluationDataset
from equity_research.evaluation_scoring import (
    JudgeContractError,
    deterministic_scores,
    semantic_scores,
    summarize_scores,
)
from equity_research.models import ModelCall, ResearchResult
from equity_research.providers import LiteLLMProvider, ProviderError
from equity_research.runtime import BudgetExceeded, RunBudget
from equity_research.sec import SECResearcher
from equity_research.tracing import ResearchTrace
from equity_research.workflow import ResearchWorkflow

ARCHITECTURES = ("workflow", "single_agent")
SUPPORTED_ARCHITECTURES = (*ARCHITECTURES, "hybrid")
USAGE_FIELDS = ("model_calls", "prompt_tokens", "completion_tokens", "total_tokens", "cost_usd")


def _total(values: list) -> int | float | None:
    """Sum complete usage values and preserve unknown totals when measurements are missing."""
    return sum(values) if all(value is not None for value in values) else None


def _usage(calls: list[ModelCall], started: float) -> dict:
    """Summarize recorded model calls, token usage, cost and elapsed time."""
    prompt = _total([call.prompt_tokens for call in calls])
    completion = _total([call.completion_tokens for call in calls])
    return {
        "model_calls": len(calls),
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": _total([prompt, completion]),
        "cost_usd": _total([call.cost_usd for call in calls]),
        "known_cost_usd": sum(call.cost_usd or 0 for call in calls),
        "unpriced_calls": sum(call.cost_usd is None for call in calls),
        "failed_model_calls": sum(call.error is not None for call in calls),
        "latency_ms": round((time.monotonic() - started) * 1000, 2),
        "calls": [call.model_dump(mode="json") for call in calls],
    }


def _error(exc: Exception) -> str:
    """Convert an exception into a credential-safe evaluation error description."""
    if isinstance(exc, (ProviderError, BudgetExceeded)):
        return str(exc)
    # Keep unexpected external error messages from exposing request headers or credentials.
    return type(exc).__name__


def _run_research(case: EvaluationCase, mode: str, settings: Settings) -> dict:
    """Execute one architecture for one evaluation case and capture its output and usage."""
    provider = LiteLLMProvider(settings)
    started = time.monotonic()
    requests = Counter()
    lock = Lock()

    def count_request(request: httpx.Request) -> None:
        """Count external HTTP requests by service across concurrent research work."""
        host = request.url.host
        service = (
            "sec"
            if host.endswith(".sec.gov")
            else ("tavily" if host == "api.tavily.com" else "other")
        )
        with lock:
            requests[service] += 1

    result = None
    error = None
    tracer = None
    try:
        with httpx.Client(timeout=30, event_hooks={"request": [count_request]}) as client:
            financial = SECResearcher(client, settings.sec_user_agent)
            business = BusinessResearcher(client, os.getenv("TAVILY_API_KEY"))
            if mode in {"workflow", "hybrid"}:
                result = ResearchWorkflow(provider, financial, business).run(
                    case.request, architecture=mode
                )
            else:
                tracer = ResearchTrace.from_environment()
                budget = RunBudget(settings.max_run_seconds, settings.max_run_tokens, tracer)
                try:
                    with (
                        tracer.span(
                            "equity_research_single_agent",
                            inputs={"request": case.request, "plan": case.baseline_plan},
                            metadata={"evaluation_case": case.case_id},
                        ) as root,
                        tracing_context(enabled=False),
                    ):
                        result = run_baseline(
                            case.request, case.baseline_plan, provider, financial, business, budget
                        )
                        root.finish({"report": result.report, "limitations": result.limitations})
                finally:
                    tracer.flush()
                result = result.model_copy(
                    update={
                        "langsmith_trace_id": tracer.trace_id,
                        "tracing_warnings": tracer.warnings,
                    }
                )
    except Exception as exc:  # noqa: BLE001 - record one failed research run and continue
        error = _error(exc)
    return {
        "result": result.model_dump(mode="json") if result else None,
        "error": error,
        "langsmith_trace_id": result.langsmith_trace_id
        if result
        else (tracer.trace_id if tracer else None),
        "usage": _usage(provider.calls, started),
        "http_requests": dict(requests),
    }


def _grade(
    case: EvaluationCase,
    dataset: EvaluationDataset,
    research: dict,
    judge_settings: Settings | None,
    *,
    strict_judge: bool = False,
) -> dict:
    """Apply financial reference checks and optional semantic grading to a saved research result."""
    started = time.monotonic()
    provider = LiteLLMProvider(judge_settings) if judge_settings else None
    judge_error = None
    judge_retry_errors = []
    if research["result"] is None:
        scores = {
            "findings": [
                {"finding_index": i, "kind": f.kind, "correct": False, "reason": "Research failed."}
                for i, f in enumerate(case.expected_findings)
            ],
            "claims": [],
            "limitations": [],
            "temporal_integrity": False,
        }
    else:
        result = ResearchResult.model_validate(research["result"])
        scores = deterministic_scores(case, dataset, result)
        if provider:
            budget = RunBudget(judge_settings.max_run_seconds, judge_settings.max_run_tokens)
            try:
                # The external judge is independent of the research graph and its traces.
                with tracing_context(enabled=False):
                    try:
                        semantic_scores(
                            case,
                            dataset,
                            result,
                            scores,
                            provider,
                            budget,
                            strict_indices=strict_judge,
                        )
                    except JudgeContractError as exc:
                        if strict_judge:
                            raise
                        judge_retry_errors.append(str(exc))
                        semantic_scores(
                            case, dataset, result, scores, provider, budget, strict_indices=True
                        )
            except (ProviderError, BudgetExceeded, ValueError) as exc:
                judge_error = str(exc)
    return {
        **scores,
        **summarize_scores(scores),
        "judge_error": judge_error,
        "judge_retry_errors": judge_retry_errors,
        "judge_usage": _usage(provider.calls if provider else [], started),
    }


def _aggregate_usage(usages: list[dict]) -> dict:
    """Combine model usage records across evaluated cases."""
    return {
        **{field: _total([row[field] for row in usages]) for field in USAGE_FIELDS},
        "known_cost_usd": sum(row["known_cost_usd"] for row in usages),
        "unpriced_calls": sum(row["unpriced_calls"] for row in usages),
        "failed_model_calls": sum(row["failed_model_calls"] for row in usages),
        "mean_latency_ms": round(sum(row["latency_ms"] for row in usages) / len(usages), 2)
        if usages
        else None,
    }


def _architecture_summary(rows: list[dict]) -> dict:
    """Aggregate finding accuracy, claim support, question passes and usage for one architecture."""
    research = [row["research"] for row in rows if "research" in row]
    grades = [row["grade"] for row in rows if "grade" in row]
    correct = sum(grade["correct_findings"] for grade in grades)
    graded = sum(grade["graded_findings"] for grade in grades)
    expected = sum(row["expected_findings"] for row in rows)
    claims = sum(grade["narrative_claims"] for grade in grades)
    cited = sum(grade["valid_citations"] for grade in grades)
    supported = sum(grade["supported_claims"] for grade in grades)
    graded_claims = sum(grade["graded_claims"] for grade in grades)
    questions_graded = sum(grade["question_passed"] is not None for grade in grades)
    questions_passed = sum(grade["question_passed"] is True for grade in grades)
    research_usage = _aggregate_usage([row["usage"] for row in research])
    judge_usage = _aggregate_usage([grade["judge_usage"] for grade in grades])
    http_requests = Counter()
    for row in research:
        http_requests.update(row["http_requests"])
    routing = [
        row["result"]["routing"]
        for row in research
        if row["result"] and row["result"].get("routing")
    ]
    return {
        "planned_questions": len(rows),
        "researched_questions": len(research),
        "scored_questions": len(grades),
        "research_errors": sum(row["error"] is not None for row in research),
        "judge_errors": sum(grade["judge_error"] is not None for grade in grades),
        "expected_findings": expected,
        "graded_findings": graded,
        "correct_findings": correct,
        "finding_accuracy": correct / expected if expected and graded == expected else None,
        "graded_finding_accuracy": correct / graded if graded else None,
        "questions_graded": questions_graded,
        "questions_passed": questions_passed,
        "question_accuracy": questions_passed / len(rows)
        if questions_graded == len(rows)
        else None,
        "narrative_claims": claims,
        "valid_citations": cited,
        "graded_claims": graded_claims,
        "supported_claims": supported,
        "citation_validity": cited / claims if claims and len(grades) == len(rows) else None,
        "claim_support": supported / claims
        if claims and graded_claims == claims and len(grades) == len(rows)
        else None,
        "research_usage": research_usage,
        "judge_usage": judge_usage,
        "total_provider_cost_usd": _total([research_usage["cost_usd"], judge_usage["cost_usd"]]),
        "http_requests": dict(http_requests),
        **(
            {
                "routing": {
                    "initial_routes": dict(Counter(item["initial_route"] for item in routing)),
                    "final_routes": dict(Counter(item["final_route"] for item in routing)),
                    "escalations": sum(
                        item["initial_route"] != item["final_route"] for item in routing
                    ),
                }
            }
            if routing
            else {}
        ),
    }


def summarize_cases(cases: list[dict], architectures: tuple[str, ...] = ARCHITECTURES) -> dict:
    """Produce equivalent aggregate results for the workflow and single-call baseline."""
    return {
        mode: _architecture_summary(
            [{"expected_findings": case["expected_findings"], **case[mode]} for case in cases]
        )
        for mode in architectures
    }


def _write_checkpoint(path: Path, report: dict) -> None:
    """Refresh aggregate metrics and atomically save the evaluation progress."""
    report["updated_at"] = datetime.now(UTC).isoformat()
    architectures = tuple(report["configuration"].get("architectures", ARCHITECTURES))
    report["summary"] = summarize_cases(report["cases"], architectures)
    report["by_category"] = {
        category: summarize_cases(
            [case for case in report["cases"] if case["category"] == category], architectures
        )
        for category in sorted({case["category"] for case in report["cases"]})
    }
    report["by_split"] = {
        split: summarize_cases(
            [case for case in report["cases"] if case["split"] == split], architectures
        )
        for split in sorted({case["split"] for case in report["cases"]})
    }
    report["total_provider_cost_usd"] = _total(
        [report["summary"][mode]["total_provider_cost_usd"] for mode in architectures]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as handle:
            temp_path = Path(handle.name)
            json.dump(report, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        temp_path.replace(path)
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)


def _settings_description(settings: Settings) -> dict:
    """Capture non-secret model settings and an endpoint fingerprint for reproducibility."""
    return {
        **settings.model_dump(mode="json", exclude={"sec_user_agent", "api_base"}),
        "api_base_fingerprint": sha256(settings.api_base.encode()).hexdigest()
        if settings.api_base
        else None,
    }


def evaluation_configuration(
    dataset: EvaluationDataset,
    dataset_hash: str,
    cases: list[EvaluationCase],
    settings: Settings,
    judge_settings: Settings | None,
    *,
    architectures: tuple[str, ...] = ARCHITECTURES,
) -> dict:
    """Record the dataset, selected requests, models and baseline used in an evaluation."""
    if (
        not architectures
        or len(set(architectures)) != len(architectures)
        or any(architecture not in SUPPORTED_ARCHITECTURES for architecture in architectures)
    ):
        raise ValueError("Select distinct supported evaluation architectures.")
    return {
        "dataset_id": dataset.dataset_id,
        "dataset_sha256": dataset_hash,
        "research_settings": _settings_description(settings),
        "judge_settings": _settings_description(judge_settings) if judge_settings else None,
        "baseline": "One reporting stage with the supplied retrieval plan and same tools.",
        **({"architectures": list(architectures)} if architectures != ARCHITECTURES else {}),
        "cases": [
            {"case_id": case.case_id, "request": case.request.model_dump(mode="json")}
            for case in cases
        ],
    }


def run_evaluation(
    dataset: EvaluationDataset,
    cases: list[EvaluationCase],
    settings: Settings,
    judge_settings: Settings | None,
    *,
    dataset_hash: str,
    output: Path,
    resume: bool = False,
    architectures: tuple[str, ...] = ARCHITECTURES,
    progress: Callable[[str], None] | None = None,
) -> dict:
    """Run and grade both architectures, resuming completed stages from a matching checkpoint."""
    configuration = evaluation_configuration(
        dataset, dataset_hash, cases, settings, judge_settings, architectures=architectures
    )
    if resume:
        if not output.is_file():
            raise ValueError("Resume requires an existing evaluation output file.")
        report = json.loads(output.read_text(encoding="utf-8"))
        if report.get("configuration") != configuration or report.get("schema_version") != 1:
            raise ValueError("Resume configuration differs from the saved evaluation.")
    else:
        if output.exists():
            raise ValueError("Evaluation output already exists. Use --resume or a new path.")
        report = {
            "schema_version": 1,
            "configuration": configuration,
            "started_at": datetime.now(UTC).isoformat(),
            "cases": [
                {
                    "case_id": case.case_id,
                    "category": case.category,
                    "split": case.split,
                    "question": case.request.question,
                    "expected_findings": len(case.expected_findings),
                    **{mode: {} for mode in architectures},
                }
                for case in cases
            ],
        }
        _write_checkpoint(output, report)
    for case, row in zip(cases, report["cases"], strict=True):
        for mode in architectures:
            entry = row[mode]
            if "research" not in entry:
                if progress:
                    progress(f"{case.case_id} {mode}: researching")
                entry["research"] = _run_research(case, mode, settings)
                _write_checkpoint(output, report)
            if "grade" not in entry:
                if progress:
                    progress(f"{case.case_id} {mode}: scoring")
                entry["grade"] = _grade(case, dataset, entry["research"], judge_settings)
                _write_checkpoint(output, report)
    return report
