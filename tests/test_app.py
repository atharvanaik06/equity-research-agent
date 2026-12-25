"""Exercise the Streamlit submission boundary without provider or SEC access."""

import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from test_research import reply

from equity_research.benchmark import _fixture_response
from equity_research.history import History
from equity_research.providers import LiteLLMProvider

pytest.importorskip("plotly")
AppTest = pytest.importorskip("streamlit.testing.v1").AppTest


def test_preview_and_reruns_do_not_submit_research(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "equity_research.web_access.context", SimpleNamespace(ip_address="127.0.0.1")
    )
    path = tmp_path / "test.sqlite3"
    monkeypatch.setenv("RESEARCH_HISTORY_DB", str(path))
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("RESEARCH_SEC_USER_AGENT", "Test contact@example.com")
    monkeypatch.setenv("RESEARCH_MODEL", "openai/test")
    monkeypatch.setenv("OPENAI_API_KEY", "offline-placeholder")
    monkeypatch.setenv("RESEARCH_MODEL_RATES", '{"openai/test":[0.1,0.5]}')
    calls = []

    def complete(**kwargs):
        calls.append(kwargs)
        return reply('{"evidence_ids":["C-ACME-revenue_growth-2024-12-31"],"comparisons":[]}')

    def offline_client(self, request, **kwargs):
        response = _fixture_response(request)
        response.request = request
        return response

    monkeypatch.setattr(httpx.Client, "send", offline_client)
    original_init = LiteLLMProvider.__init__
    monkeypatch.setattr(
        LiteLLMProvider,
        "__init__",
        lambda self, settings: original_init(self, settings, completion=complete),
    )
    app = AppTest.from_file(
        str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30
    ).run()
    app.text_area[0].input("Calculate ACME revenue growth for 2024.")
    app.selectbox[1].select(2)
    app.multiselect[0].set_value(["ACME"]).run()
    assert not app.exception and app.button[0].disabled
    assert any("Single call" in caption.value for caption in app.caption)
    app.toggle[0].set_value(True).run()
    assert not calls
    app.button[0].click().run()
    assert not app.exception and not app.error
    history = History(path)
    deadline = time.monotonic() + 10
    while history.runs()[0]["status"] == "Running" and time.monotonic() < deadline:
        time.sleep(0.05)
    app.run()
    assert len(history.runs()) == 1
    assert history.runs()[0]["route"] == "single_call"
    assert app.get("graphviz_chart")
    next(b for b in app.button if "FinancialAnswerSelection" in b.label).click().run()
    assert not app.exception
    assert any("Select the verified financial evidence" in item.value for item in app.code)
    next(b for b in app.button if b.label == "Open research report").click().run()
    assert not app.exception
    assert app.get("plotly_chart") and app.get("download_button")
    app.run()
    assert len(calls) == 1

    reopened = AppTest.from_file(
        str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=15
    ).run()
    reopened.radio[0].set_value("Trace history").run()
    assert not reopened.exception and reopened.get("graphviz_chart")
    assert any(b.label == "Download trace" for b in reopened.get("download_button"))
    reopened.text_input[0].input("no such ticker").run()
    assert reopened.info[0].value == "No matching runs."
    reopened.radio[0].set_value("Architecture").run()
    reopened.selectbox[0].select("claim_repair").run()
    assert not reopened.exception and reopened.subheader[0].value == "Claim repair"
    assert len(calls) == 1


def test_evaluation_view_uses_saved_scores_and_preserves_pending(tmp_path):
    """Check filtered totals and missing usage without relying on ignored report files."""
    import json
    from hashlib import sha256

    from test_evaluation import DATASET_PATH, reference_result

    from equity_research import evaluation
    from equity_research.evaluation_data import EvaluationDataset
    from equity_research.evaluation_ui import BUNDLES

    reports = tmp_path / "reports"
    reports.mkdir()
    refs = tmp_path / "evaluations"
    refs.mkdir()
    raw = DATASET_PATH.read_bytes()
    (refs / "references.json").write_bytes(raw)
    dataset = EvaluationDataset.load(DATASET_PATH)
    for name, key in zip(BUNDLES["V2 · Recovered"], ["C01", "F03"], strict=True):
        case = dataset.select(None, [key], None)[0]
        result = reference_result(dataset, case)
        research = {
            "result": result.model_dump(mode="json"),
            "error": None,
            "http_requests": {},
            "usage": evaluation._usage(
                [
                    evaluation.ModelCall(
                        model="offline",
                        schema_name="Test",
                        latency_ms=1,
                        prompt_tokens=40,
                        completion_tokens=10,
                        cost_usd=0.001,
                    ),
                    evaluation.ModelCall(model="offline", schema_name="Test", latency_ms=1),
                ],
                time.monotonic(),
            ),
        }
        entry = {"research": research, "grade": evaluation._grade(case, dataset, research, None)}
        config = evaluation.evaluation_configuration(
            dataset,
            sha256(raw).hexdigest(),
            [case],
            evaluation.Settings(),
            None,
            architectures=("hybrid",),
        )
        row = {
            "case_id": key,
            "question": case.request.question,
            "split": case.split,
            "category": case.category,
            "expected_findings": len(case.expected_findings),
            "hybrid": entry,
        }
        (reports / name).write_text(
            json.dumps({"schema_version": 1, "configuration": config, "cases": [row]})
        )

    app = AppTest.from_string(
        f"from pathlib import Path\nfrom equity_research.evaluation_ui import evaluations\nevaluations(Path({str(tmp_path)!r}))"
    ).run()
    assert not app.exception and not app.error
    assert app.metric[0].value == "—"
    assert any("100 reported tokens" in c.value for c in app.caption)
    assert any("2 unpriced calls" in c.value for c in app.caption)
    assert any("60.381684" in t.value for t in app.text)
    app.selectbox[1].select("holdout").run()
    assert app.metric[0].value == "100.0%"
    assert len(app.get("plotly_chart")) == 4
    app.text_input[0].input("unknown question").run()
    assert app.info[0].value == "No matching questions."


def test_blocked_run_preserves_evidence_and_retry_needs_submission(monkeypatch, tmp_path):
    """A live-shaped request cannot make a model call over budget, even after retry navigation."""
    path = tmp_path / "budget.sqlite3"
    monkeypatch.setattr(
        "equity_research.web_access.context", SimpleNamespace(ip_address="127.0.0.1")
    )
    monkeypatch.setenv("RESEARCH_HISTORY_DB", str(path))
    monkeypatch.setenv("RESEARCH_MODEL", "openai/test")
    monkeypatch.setenv("RESEARCH_MODEL_RATES", '{"openai/test":[1,1]}')
    monkeypatch.setenv("RESEARCH_MAX_RUN_USD", "0.0001")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-key-for-tests")
    monkeypatch.setenv("RESEARCH_SEC_USER_AGENT", "Offline test contact@example.com")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    attempted = []

    def offline_client(self, request, **kwargs):
        response = _fixture_response(request)
        response.request = request
        return response

    monkeypatch.setattr(httpx.Client, "send", offline_client)
    original = LiteLLMProvider.__init__
    monkeypatch.setattr(
        LiteLLMProvider,
        "__init__",
        lambda self, settings: original(
            self, settings, completion=lambda **kw: attempted.append(kw)
        ),
    )
    app = AppTest.from_file(
        str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=15
    ).run()
    question = "Calculate ACME revenue growth for 2024."
    app.text_area[0].input(question)
    app.selectbox[1].select(2)
    app.multiselect[0].set_value(["ACME"])
    app.toggle[0].set_value(True).run()
    app.button[0].click().run()
    history = History(path)
    from test_history import wait_until_finished

    run, spans = wait_until_finished(history, history.runs()[0]["id"])
    assert run["status"] == "Partial"
    assert "per-question budget" in run["result"] and "C-ACME-revenue_growth" in run["result"]
    assert not any(s["kind"] == "llm" for s in spans)
    app.run()
    next(b for b in app.button if b.label == "Review and retry").click().run()
    assert not app.exception and app.text_area[0].value == question
    assert app.multiselect[0].value == ["ACME"] and app.selectbox[1].value == 2
    assert not attempted and len(history.runs()) == 1


def test_download_and_source_boundaries(tmp_path):
    from zipfile import ZipFile

    from equity_research.web_access import safe_url, workbook_bytes

    folder = tmp_path / "reports"
    folder.mkdir()
    book = folder / "research.xlsx"
    book.write_bytes(b"invalid")
    assert workbook_bytes(book, folder) is None
    with ZipFile(book, "w") as archive:
        archive.writestr("[Content_Types].xml", "types")
        archive.writestr("xl/workbook.xml", "data")
    assert workbook_bytes(book, folder) == book.read_bytes()
    assert workbook_bytes(book, tmp_path) is None
    link = folder / "other.xlsx"
    link.symlink_to(book)
    assert workbook_bytes(link, folder) is None
    with ZipFile(book, "a") as archive:
        archive.writestr("xl/vbaProject.bin", b"")
    assert workbook_bytes(book, folder) is None
    assert safe_url("https://www.sec.gov/example")
    assert not safe_url("javascript:alert(1)")
    assert not safe_url("file:///private/key")
