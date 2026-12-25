"""Exercise application cost gates and cross-session behavior using only local fixtures."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from test_research import reply

from equity_research.config import Settings
from equity_research.history import ActiveRun, History
from equity_research.models import ReportDraft
from equity_research.providers import LiteLLMProvider
from equity_research.runtime import BudgetExceeded
from equity_research.spending import AppLimits, Spending, daily_usage, rates

REQUEST = {"question": "Compare ACME and BETA", "tickers": ["ACME", "BETA"]}
MODEL = Settings(model="test/offline", api_base=None)


def limits(**kwargs):
    return AppLimits(model_rates={MODEL.model: (1, 1)}, **kwargs)


def test_refresh_deduplication_and_workspace_boundaries(tmp_path):
    path = tmp_path / "history.db"
    first = History(path, "one")
    other = History(path, "two")
    run = first.start(REQUEST, "hybrid", False)
    with pytest.raises(ActiveRun, match=run):
        History(path, "one").start(REQUEST, "hybrid", False)
    assert not other.runs()
    with pytest.raises(LookupError):
        other.read(run)
    with pytest.raises(LookupError):
        other.record(run, "bad", name="bad")
    other.fail(run, "error")
    assert first.runs()[0]["status"] == "Running"
    first.fail(run, "test")
    assert first.start(REQUEST, "hybrid", False) != run


def test_parallel_daily_reservations_and_reconciliation(tmp_path):
    path = tmp_path / "history.db"
    accounts = [History(path, key) for key in ("one", "two")]
    budgets = [
        Spending(h, h.start(REQUEST, "hybrid", False), MODEL, limits(daily_usd="0.01"))
        for h in accounts
    ]

    def reserve(budget):
        try:
            return budget.reserve(3000, 4000)
        except BudgetExceeded:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, budgets))
    assert results.count(None) == 1
    blocked = results.index(None)
    accepted = 1 - blocked
    budgets[accepted].settle(results[accepted], 0.002)
    budgets[blocked].reserve(3000, 4000)
    with History(path).connection() as db:
        assert tuple(daily_usage(db)) == (9000000, 2, 2, 1)


def test_unpriced_retry_is_blocked_before_second_call(tmp_path):
    history = History(tmp_path / "history.db")
    run = history.start(REQUEST, "hybrid", False)
    provider = LiteLLMProvider(MODEL, completion=lambda **kwargs: reply("bad JSON"))
    provider.spending = Spending(history, run, MODEL, limits(max_run_usd="0.0075"))
    with pytest.raises(BudgetExceeded, match="per-question"):
        provider.generate(ReportDraft, "Write a report", {})
    assert len(provider.calls) == 1
    with history.connection() as db:
        assert daily_usage(db)[3] == 1


def test_retries_settle_reported_charge(tmp_path):
    history = History(tmp_path / "history.db")
    run = history.start(REQUEST, "hybrid", False)
    responses = iter(["malformed", '{"title":"Test","claims":[],"limitations":[]}'])

    def completion(**kwargs):
        response = reply(next(responses))
        response._hidden_params = {"response_cost": 0.001}
        return response

    provider = LiteLLMProvider(MODEL, completion=completion)
    provider.spending = Spending(history, run, MODEL, limits(max_run_usd="0.0075"))
    assert provider.generate(ReportDraft, "Write a report", {}).title == "Test"
    with history.connection() as db:
        assert tuple(daily_usage(db)) == (2000000, 2, 1, 0)


def test_unknown_models_blocked_unless_explicitly_priced():
    with pytest.raises(BudgetExceeded, match="RESEARCH_MODEL_RATES"):
        rates(MODEL, AppLimits(model_rates={}))
    assert rates(MODEL, limits()) == (1000, 1000)
    assert all(
        rate > 0 for rate in rates(Settings(model="openai/gpt-6-luna", api_base=None), limits())
    )


def test_workspace_sign_in_requires_allowlisted_subject(monkeypatch):
    pytest.importorskip("streamlit")
    from equity_research import web_access

    class User(dict):
        is_logged_in = True

    identity = User(sub="first", iss="issuer", is_logged_in=True)
    monkeypatch.setattr(web_access, "find_spec", lambda name: True)
    monkeypatch.setattr(web_access, "user", identity)
    monkeypatch.setattr(web_access, "sidebar", SimpleNamespace(button=lambda _: False))
    monkeypatch.setattr(web_access, "warning", lambda _: None)

    def stop():
        raise PermissionError

    monkeypatch.setattr(web_access, "stop", stop)
    first = web_access.workspace_id({"first"})
    identity["sub"] = "second"
    with pytest.raises(PermissionError):
        web_access.workspace_id({"first"})
    assert web_access.workspace_id({"second"}) != first
    monkeypatch.setattr(web_access, "get_option", lambda name: "0.0.0.0")
    with pytest.raises(PermissionError):
        web_access.workspace_id(set())
