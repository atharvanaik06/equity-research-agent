"""Background research jobs. The worker never calls Streamlit or touches its state."""

import os
import time
from dataclasses import replace
from datetime import date
from functools import partial
from threading import Thread

import httpx

from equity_research.benchmark import _fixture_response, _scripted_completion, benchmark_cases
from equity_research.business import BusinessResearcher
from equity_research.excel import default_excel_path
from equity_research.history import History
from equity_research.models import ResearchResult
from equity_research.providers import LiteLLMProvider
from equity_research.sec import SECResearcher
from equity_research.spending import AppLimits, Spending, rates
from equity_research.tracing import ResearchTrace
from equity_research.workflow import ResearchWorkflow


def demo_case():
    """Combine two existing fixtures to exercise parallel research without external calls."""
    financial, *_, business = benchmark_cases()
    question = "What was ACME's revenue growth over the last two years? Explain its manufacturing strategy."
    return replace(
        financial,
        request=financial.request.model_copy(update={"question": question, "as_of": date.today()}),
        plan=financial.plan.model_copy(
            update={"objectives": [question], "business_queries": business.plan.business_queries}
        ),
        expected=financial.expected + business.expected,
    )


def run_research(request, settings, architecture, workbook, tracer, demo=None, spending=None):
    """Run the production graph with isolated live or entirely synthetic clients."""
    transport = None
    completion = None
    user_agent = settings.sec_user_agent
    search_key = os.getenv("TAVILY_API_KEY")
    if demo:
        transport = httpx.MockTransport(_fixture_response)
        scripted = _scripted_completion(demo)
        user_agent, search_key = "Offline demo", "offline"
        settings = settings.model_copy(update={"model": "demo/scripted"})

        def completion(**kwargs):
            # Pace the simulated responses so each phase is visible in the live monitor.
            time.sleep(0.9)
            return scripted(**kwargs)

    with httpx.Client(timeout=30, transport=transport) as client:
        provider = (
            LiteLLMProvider(settings, completion=completion) if demo else LiteLLMProvider(settings)
        )
        provider.spending = spending
        workflow = ResearchWorkflow(
            provider,
            SECResearcher(client, user_agent),
            BusinessResearcher(client, search_key),
        )
        return workflow.run(
            request,
            architecture=architecture,
            tracer=tracer,
            excel_output=default_excel_path() if workbook else None,
        )


def launch(
    history: History, request, settings, architecture, workbook=False, demo=None, limits=None
):
    """Allocate a durable identifier before starting a single background job."""
    limits = limits or AppLimits()
    if not demo:
        rates(settings, limits)
    tracer = ResearchTrace() if demo else ResearchTrace.from_environment()
    run_id = history.start(tracer.redact(request), architecture, bool(demo))
    tracer.record = partial(history.record, run_id)

    def execute():
        try:
            spending = None if demo else Spending(history, run_id, settings, limits)
            result = run_research(request, settings, architecture, workbook, tracer, demo, spending)
            history.finish(run_id, ResearchResult.model_validate(tracer.redact(result)))
        except Exception as exc:  # noqa: BLE001 - terminal job failure
            history.fail(run_id, tracer.redact(f"{type(exc).__name__}: {exc}"))

    worker = Thread(target=execute, name=f"research-{run_id}", daemon=True)
    try:
        worker.start()
    except RuntimeError as exc:
        history.fail(run_id, str(exc))
    return run_id
