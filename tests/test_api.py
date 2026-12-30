"""HTTP boundary checks: verified identity, isolated keys/history, jobs and restart recovery."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from pydantic import BaseModel, SecretStr

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from equity_research import api
from equity_research.api import APISettings, create_app
from equity_research.config import Settings
from equity_research.history import History
from equity_research.providers import LiteLLMProvider


def auth_response(request):
    token = request.headers["authorization"].removeprefix("Bearer ")
    if token == "unavailable":
        return httpx.Response(503)
    if token not in {"alice", "bob", "charlie"}:
        return httpx.Response(401)
    user_id = str(UUID(int={"alice": 1, "bob": 2, "charlie": 3}[token]))
    assert str(request.url) == "https://example.supabase.co/auth/v1/user"
    assert request.headers["apikey"] == "sb_publishable_test"
    return httpx.Response(200, json={"id": user_id, "role": "authenticated"})


@pytest.fixture
def config(tmp_path):
    return APISettings(
        data_dir=tmp_path,
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="sb_publishable_test",
        allowed_models=["openai/test"],
        cors_origins=["http://localhost:5173"],
    )


@pytest.fixture
def client(config, monkeypatch):
    monkeypatch.setenv("RESEARCH_SEC_USER_AGENT", "Test contact@example.com")
    monkeypatch.setenv("RESEARCH_MODEL_RATES", '{"openai/test":[0.1,0.5]}')
    with TestClient(
        create_app(config, auth_transport=httpx.MockTransport(auth_response))
    ) as client:
        yield client


def headers(user="alice"):
    return {"Authorization": f"Bearer {user}"}


def body(key="alice-private-key"):
    return {
        "request": {"question": "What was ACME revenue growth?", "tickers": ["ACME"]},
        "model": "openai/test",
        "api_key": key,
    }


def wait_for_run(client, run_id, user="alice"):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        response = client.get(f"/v1/runs/{run_id}", headers=headers(user))
        assert response.status_code == 200
        run = response.json()
        if run["status"] != "Running":
            return run
        time.sleep(0.02)
    pytest.fail("Research did not finish")


def test_identity_is_verified_and_validation_never_echoes_keys(client):
    assert client.get("/healthz").status_code == 200
    assert client.get("/v1/runs").status_code == 401
    assert client.get("/v1/me", headers=headers("invalid")).status_code == 401
    assert client.get("/v1/me", headers=headers("unavailable")).status_code == 503
    response = client.post(
        "/v1/runs", headers=headers(), json={**body(), "api_key": {"secret": "raw"}}
    )
    assert response.status_code == 422
    assert "raw" not in response.text and "secret" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert (
        client.post(
            "/v1/runs", headers=headers(), json={**body(), "model": "openai/other"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/v1/runs", headers=headers(), json={**body(), "api_base": "https://other.test"}
        ).status_code
        == 422
    )
    preflight = client.options(
        "/v1/runs",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert preflight.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert (
        "access-control-allow-origin"
        not in client.get("/healthz", headers={"Origin": "https://untrusted.test"}).headers
    )


def test_demo_runs_real_workflow_and_is_private(client):
    response = client.post("/v1/demo", headers=headers())
    assert response.status_code == 202
    run_id = response.json()["id"]
    result = wait_for_run(client, run_id)
    assert result["status"] in {"Complete", "Partial"}
    assert result["result"]["report"]["claims"]
    assert "owner" not in result and "workspace" not in result
    assert client.get(f"/v1/runs/{run_id}", headers=headers("bob")).status_code == 404
    assert client.get("/v1/runs", headers=headers("bob")).json() == {"runs": []}
    assert len(client.get("/v1/runs", headers=headers()).json()["runs"]) == 1


def test_keys_and_budgets_are_user_scoped_and_capacity_is_bounded(client, monkeypatch, config):
    release = Event()
    seen = []

    def execute(body, settings, history, run_id, tracer, limits):
        key = body.api_key.get_secret_value()
        seen.append((key, history.path, settings.api_base))
        tracer.record("credential-test", name="check", inputs=tracer.redact({"value": key}))
        assert release.wait(10)
        raise RuntimeError(key)

    monkeypatch.setattr(api, "execute_live", execute)
    try:
        first = client.post("/v1/runs", headers=headers(), json=body())
        assert first.status_code == 202
        assert client.post("/v1/runs", headers=headers(), json=body()).status_code == 409
        second = client.post("/v1/runs", headers=headers("bob"), json=body("bob-private-key"))
        assert second.status_code == 202
        assert client.post("/v1/runs", headers=headers("charlie"), json=body()).status_code == 429
    finally:
        release.set()
    for response, user in [(first, "alice"), (second, "bob")]:
        result = wait_for_run(client, response.json()["id"], user)
        assert result["status"] == "Failed"
        assert "private-key" not in json.dumps(result)
    assert {row[0] for row in seen} == {"alice-private-key", "bob-private-key"}
    assert len({row[1] for row in seen}) == 2
    assert all(row[2] is None for row in seen)
    for path in config.data_dir.glob("*.sqlite3"):
        with History(path).connection() as db:
            persisted = "\n".join(db.iterdump())
            assert "private-key" not in persisted


def test_demo_mode_cannot_spend_provider_credits(tmp_path):
    with TestClient(create_app(APISettings(auth_mode="demo", data_dir=tmp_path))) as client:
        assert client.get("/v1/me").json()["demo_only"]
        assert client.post("/v1/runs", json=body()).status_code == 403


def test_restart_interrupts_old_jobs_and_rejects_multiple_workers(tmp_path):
    config = APISettings(auth_mode="demo", data_dir=tmp_path)
    history = History(tmp_path / "local-demo.sqlite3", "local-demo")
    run_id = history.start(body()["request"], "hybrid", False)
    with TestClient(create_app(config)) as client:
        assert client.get(f"/v1/runs/{run_id}").json()["status"] == "Interrupted"
        with (
            pytest.raises(RuntimeError, match="exactly one"),
            TestClient(create_app(config)),
        ):
            pass


def test_supabase_is_required_for_default_server(tmp_path):
    with (
        pytest.raises(RuntimeError, match="SUPABASE_URL"),
        TestClient(create_app(APISettings(data_dir=tmp_path))),
    ):
        pass


def test_provider_uses_explicit_keys_in_parallel_without_environment_changes(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "server-key-must-not-be-used")
    monkeypatch.setenv("OPENAI_API_BASE", "https://untrusted.test")

    class Answer(BaseModel):
        ok: bool

    def call(key):
        def completion(**kwargs):
            assert kwargs["api_key"] == key
            assert kwargs["api_base"] == "https://api.openai.com/v1"
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok":true}'))]
            )

        provider = LiteLLMProvider(
            Settings(model="openai/test", api_base=None), completion, api_key=SecretStr(key)
        )
        assert provider.generate(Answer, "Test", {}).ok
        assert key not in json.dumps([c.model_dump() for c in provider.calls])

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(call, ["alice-private-key", "bob-private-key"]))
    import os

    assert os.environ["OPENAI_API_KEY"] == "server-key-must-not-be-used"
