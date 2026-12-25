"""Local persistence, concurrent branch relationships and failure recovery."""

import json
import time
from threading import Event

from equity_research import runner
from equity_research.config import Settings
from equity_research.history import History


def wait_until_finished(history, run_id):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        run, spans = history.read(run_id)
        if run["ended"]:
            return run, spans
        time.sleep(0.05)
    raise AssertionError("Research did not terminate")


def test_live_offline_trace_persists_nested_steps(monkeypatch, tmp_path):
    """Pause at a model call and inspect its unfinished row from a second connection."""
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setattr(runner.ResearchTrace, "from_environment", lambda: 1 / 0)
    secret = "credential-should-be-masked"
    monkeypatch.setenv("TEST_API_KEY", secret)
    started, release = Event(), Event()
    scripted = runner._scripted_completion

    def pause(case):
        def reply(**kwargs):
            started.set()
            assert release.wait(6)
            return scripted(case)(**kwargs)

        return reply

    monkeypatch.setattr(runner, "_scripted_completion", pause)
    case = runner.demo_case()
    history = History(tmp_path / "history.db")
    request = case.request.model_copy(update={"question": case.request.question + " " + secret})
    run_id = runner.launch(history, request, Settings(), "hybrid", demo=case)
    try:
        assert started.wait(5)
        live, events = History(history.path).read(run_id)
        assert live["status"] == "Running"
        assert any(s["name"] == "ResearchPlan" and s["ended"] is None for s in events)
    finally:
        release.set()
    run, spans = wait_until_finished(history, run_id)
    assert run["result"] and run["calls"] >= 3 and run["demo"]
    assert secret not in json.dumps([run, spans])
    assert "[REDACTED]" in json.dumps(spans)
    by_id = {s["id"]: s for s in spans}
    parents = {(s["name"], by_id[s["parent"]]["name"]) for s in spans if s["parent"]}
    assert ("SEC request", "financial_researcher") in parents
    assert ("Tavily search", "business_researcher") in parents
    assert ("ResearchPlan", "planner") in parents
    analysis = next(s for s in spans if s["name"] == "quantitative_analyst")
    assert analysis["outputs"]["previous_values"]["calculations"] == []
    assert len(analysis["outputs"]["state_updates"]["calculations"]) == 2
    assert all(s["ended"] and s["ended"] >= s["started"] for s in spans)


def test_failed_job_redacts_errors_and_preserves_history(tmp_path, monkeypatch):
    def broken(*args):
        raise RuntimeError("sk-secretkey1234567890")

    monkeypatch.setattr(runner, "run_research", broken)
    case = runner.demo_case()
    history = History(tmp_path / "history.db")
    run_id = runner.launch(history, case.request, Settings(), "hybrid", demo=case)
    run, _ = wait_until_finished(history, run_id)
    assert run["status"] == "Failed"
    assert run["error"] == "RuntimeError: [REDACTED]"
    assert History(history.path).runs()[0]["id"] == run_id


def test_reopening_interrupted_run_keeps_last_event(tmp_path, monkeypatch):
    """A stopped process cannot leave a run permanently marked active."""
    history = History(tmp_path / "history.db")
    case = runner.demo_case()
    run_id = history.start(case.request.model_dump(), "hybrid", True)
    history.record(run_id, "first", name="planner", kind="chain", inputs={})

    def stopped(pid, signal):
        assert signal == 0
        raise ProcessLookupError

    monkeypatch.setattr("equity_research.history.os.kill", stopped)
    run, spans = History(history.path).read(run_id)
    assert run["status"] == "Interrupted"
    assert run["ended"] == spans[0]["started"]
    assert spans[0]["name"] == "planner"
