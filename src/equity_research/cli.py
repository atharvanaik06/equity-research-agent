import argparse
import os
import sys
from datetime import date
from pathlib import Path

import httpx
from dotenv import load_dotenv
from pydantic import ValidationError

from equity_research.business import BusinessResearcher
from equity_research.config import Settings
from equity_research.excel import excel_requested
from equity_research.models import ResearchRequest
from equity_research.providers import LiteLLMProvider, ProviderError
from equity_research.reporting import render_markdown
from equity_research.sec import SECResearcher
from equity_research.valuation import DCFInputs, discounted_cash_flow
from equity_research.workflow import ResearchWorkflow


def main() -> int:
    """Parse CLI commands and dispatch research, valuation, benchmarking or evaluation."""
    load_dotenv()
    parser = argparse.ArgumentParser(description="Multi-agent equity research assistant")
    commands = parser.add_subparsers(dest="command", required=True)
    research = commands.add_parser("research", help="Run the evidence-backed research workflow")
    research.add_argument("question")
    research.add_argument(
        "--ticker",
        action="append",
        type=str.upper,
        required=True,
        help="SEC-listed ticker symbol (repeat for multiple companies)",
    )
    research.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    research.add_argument("--annual-periods", type=int, default=3)
    research.add_argument("--model", help="LiteLLM provider/model; overrides RESEARCH_MODEL")
    research.add_argument(
        "--architecture",
        choices=["hybrid", "workflow"],
        default="hybrid",
        help="Automatically route financial questions, or force the full multi-agent workflow",
    )
    research.add_argument(
        "--dry-run", action="store_true", help="Preview the initial route without API calls"
    )
    research.add_argument("--output", type=Path, help="Save the full structured result as JSON")
    research.add_argument(
        "--excel-output",
        type=Path,
        help="Create an Excel workbook with native charts using Excel MCP",
    )
    benchmark = commands.add_parser(
        "benchmark", help="Compare the workflow and a single-call baseline"
    )
    benchmark.add_argument("--model", help="LiteLLM provider/model; overrides RESEARCH_MODEL")
    benchmark.add_argument(
        "--mock", action="store_true", help="Exercise the benchmark using scripted responses"
    )
    benchmark.add_argument("--output", type=Path, help="Save benchmark results as JSON")
    evaluate = commands.add_parser(
        "evaluate", help="Evaluate selected architectures on sourced research questions"
    )
    evaluate.add_argument(
        "--dataset",
        type=Path,
        default=Path("evaluations/initial_cases.json"),
        help="Path to the sourced evaluation dataset",
    )
    evaluate.add_argument(
        "--split",
        choices=["development", "holdout", "all"],
        help="Default: development, or all splits when selecting explicit case IDs",
    )
    evaluate.add_argument("--case", action="append", help="Select a case ID (repeatable)")
    evaluate.add_argument("--limit", type=int, help="Limit the number of selected questions")
    evaluate.add_argument("--model", help="Research provider/model; overrides RESEARCH_MODEL")
    evaluate.add_argument(
        "--architecture",
        action="append",
        choices=["workflow", "single_agent", "hybrid"],
        help="Select an architecture (repeatable); defaults to workflow and single_agent",
    )
    judge = evaluate.add_mutually_exclusive_group()
    judge.add_argument(
        "--judge-model", help="Separate semantic judge model (default: research model)"
    )
    judge.add_argument("--no-judge", action="store_true", help="Score structured findings only")
    evaluate.add_argument(
        "--dry-run", action="store_true", help="Validate and preview without API calls"
    )
    evaluate.add_argument("--output", type=Path, help="Path to checkpointed JSON results")
    evaluate.add_argument(
        "--resume", action="store_true", help="Resume an existing matching output file"
    )
    dcf = commands.add_parser("dcf", help="Value explicit annual unlevered cash flow assumptions")
    dcf.add_argument("--cash-flows", nargs="+", type=float, required=True)
    dcf.add_argument("--discount-rate", type=float, required=True)
    dcf.add_argument("--terminal-growth", type=float, required=True)
    dcf.add_argument("--net-debt", type=float, required=True)
    dcf.add_argument("--shares", type=float, required=True)
    args = parser.parse_args()

    try:
        if args.command == "dcf":
            result = discounted_cash_flow(
                DCFInputs(
                    annual_free_cash_flows=args.cash_flows,
                    discount_rate=args.discount_rate,
                    terminal_growth=args.terminal_growth,
                    net_debt=args.net_debt,
                    shares_outstanding=args.shares,
                )
            )
            print(result.model_dump_json(indent=2))
            return 0

        settings = Settings(**({"model": args.model} if args.model else {}))
        if args.command == "evaluate":
            import json
            from datetime import UTC, datetime
            from hashlib import sha256

            from equity_research.evaluation import (
                ARCHITECTURES,
                evaluation_configuration,
                run_evaluation,
            )
            from equity_research.evaluation_data import EvaluationDataset
            from equity_research.routing import choose_route

            raw = args.dataset.read_bytes()
            dataset = EvaluationDataset.model_validate_json(raw)
            dataset_hash = sha256(raw).hexdigest()
            cases = dataset.select(args.split, args.case, args.limit)
            architectures = tuple(dict.fromkeys(args.architecture or ARCHITECTURES))
            judge_settings = (
                None
                if args.no_judge
                else settings.model_copy(update={"model": args.judge_model or settings.model})
            )
            if args.dry_run:
                print(
                    json.dumps(
                        {
                            "configuration": evaluation_configuration(
                                dataset,
                                dataset_hash,
                                cases,
                                settings,
                                judge_settings,
                                architectures=architectures,
                            ),
                            "questions": len(cases),
                            "research_runs": len(cases) * len(architectures),
                            "expected_findings_per_architecture": sum(
                                len(case.expected_findings) for case in cases
                            ),
                            "api_calls_made": 0,
                            **(
                                {
                                    "hybrid_initial_routes": [
                                        {
                                            "case_id": case.case_id,
                                            **choose_route(
                                                case.request,
                                                excel=excel_requested(case.request.question),
                                            )[0].model_dump(
                                                mode="json", include={"initial_route", "reason"}
                                            ),
                                        }
                                        for case in cases
                                    ]
                                }
                                if "hybrid" in architectures
                                else {}
                            ),
                        },
                        indent=2,
                    )
                )
                return 0
            if args.resume and args.output is None:
                raise ValueError("--resume needs the previous --output path.")
            output = args.output or Path("reports") / (
                "evaluation-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + ".json"
            )
            result = run_evaluation(
                dataset,
                cases,
                settings,
                judge_settings,
                dataset_hash=dataset_hash,
                output=output,
                resume=args.resume,
                architectures=architectures,
                progress=lambda message: print(message, file=sys.stderr, flush=True),
            )
            print(
                json.dumps(
                    {
                        "output": str(output),
                        "summary": result["summary"],
                        "total_provider_cost_usd": result["total_provider_cost_usd"],
                    },
                    indent=2,
                )
            )
            return 0
        if args.command == "benchmark":
            import json

            from equity_research.benchmark import run_benchmark

            result = run_benchmark(settings, mock=args.mock)
            output = json.dumps(result, indent=2)
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(output + "\n", encoding="utf-8")
            print(output)
            return 0
        request = ResearchRequest(
            question=args.question,
            tickers=args.ticker,
            as_of=args.as_of,
            annual_periods=args.annual_periods,
        )
        if args.output and args.output.suffix.lower() == ".xlsx":
            if args.excel_output and args.excel_output != args.output:
                raise ValueError("Use one Excel output path.")
            args.excel_output, args.output = args.output, None
        if args.dry_run:
            import json

            from equity_research.routing import choose_route

            if request.as_of > date.today():
                raise ValueError("The research date must not be in the future.")
            routing, plan = choose_route(
                request,
                architecture=args.architecture,
                excel=bool(args.excel_output) or excel_requested(request.question),
            )
            print(
                json.dumps(
                    {
                        "routing": routing.model_dump(
                            mode="json", include={"initial_route", "reason"}
                        ),
                        "deterministic_plan": plan.model_dump(mode="json") if plan else None,
                        "api_calls_made": 0,
                    },
                    indent=2,
                )
            )
            return 0
        with httpx.Client(timeout=30) as client:
            workflow = ResearchWorkflow(
                LiteLLMProvider(settings),
                SECResearcher(client, settings.sec_user_agent),
                BusinessResearcher(client, os.getenv("TAVILY_API_KEY")),
            )
            result = workflow.run(
                request, excel_output=args.excel_output, architecture=args.architecture
            )
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
        print(render_markdown(result))
        if result.langsmith_trace_id:
            print(f"LangSmith trace ID: {result.langsmith_trace_id}")
        for warning in result.tracing_warnings:
            print(f"Tracing: {warning}", file=sys.stderr)
        if result.excel_artifact:
            print(f"Excel workbook: {result.excel_artifact.path}")
            print(f"Native charts: {len(result.excel_artifact.chart_sheets)}")
        elif args.excel_output or excel_requested(request.question):
            return 2
        return 0 if result.facts or result.business_evidence else 2
    except (ValueError, ValidationError, ProviderError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
