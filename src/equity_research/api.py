"""Single-instance HTTP API with Supabase sign-in and per-run provider credentials."""

import fcntl
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date
from functools import partial
from hashlib import sha256
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from equity_research.business import BusinessResearcher
from equity_research.config import Settings
from equity_research.excel import excel_requested
from equity_research.history import ActiveRun, History
from equity_research.models import ResearchRequest, ResearchResult, Schema
from equity_research.providers import LiteLLMProvider
from equity_research.runner import demo_case, run_research
from equity_research.runtime import BudgetExceeded
from equity_research.sec import SECResearcher
from equity_research.spending import AppLimits, Spending, rates
from equity_research.tracing import ResearchTrace
from equity_research.workflow import ResearchWorkflow


class APISettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="API_", extra="ignore")

    auth_mode: Literal["supabase", "demo"] = "supabase"
    supabase_url: str = ""
    supabase_publishable_key: SecretStr = SecretStr("")
    cors_origins: list[str] = Field(default_factory=list)
    data_dir: Path = Path("reports/api")
    max_concurrent_runs: int = Field(default=2, ge=1, le=8)
    allowed_models: list[str] = Field(default_factory=lambda: ["openai/gpt-4o-mini"])


class CreateRun(Schema):
    request: ResearchRequest
    model: str = Field(min_length=1, max_length=150)
    api_key: SecretStr = Field(min_length=8, max_length=4096)
    tavily_api_key: SecretStr | None = Field(default=None, min_length=8, max_length=4096)
    architecture: Literal["hybrid", "workflow"] = "hybrid"


def execute_live(body, settings, history, run_id, tracer, limits):
    """Build isolated clients. Never write a visitor's keys to process environment or storage."""
    provider = LiteLLMProvider(settings, api_key=body.api_key)
    provider.spending = Spending(history, run_id, settings, limits)
    search_key = body.tavily_api_key.get_secret_value() if body.tavily_api_key else None
    with httpx.Client(timeout=30) as client:
        workflow = ResearchWorkflow(
            provider,
            SECResearcher(client, settings.sec_user_agent),
            BusinessResearcher(client, search_key),
        )
        return workflow.run(body.request, architecture=body.architecture, tracer=tracer)


def create_app(config: APISettings | None = None, *, auth_transport=None) -> FastAPI:
    """Create the application; validate deployment settings when the server starts."""
    config = config or APISettings()
    bearer = HTTPBearer(auto_error=False)
    slots = BoundedSemaphore(config.max_concurrent_runs)

    @asynccontextmanager
    async def lifespan(app):
        if config.auth_mode == "supabase":
            url = httpx.URL(config.supabase_url)
            if url.scheme != "https" or not url.host or url.userinfo or url.query or url.fragment:
                raise RuntimeError("Set API_SUPABASE_URL to your project's HTTPS URL.")
            if url.path not in {"", "/"}:
                raise RuntimeError("API_SUPABASE_URL must not include a path.")
            if not config.supabase_publishable_key.get_secret_value().startswith("sb_publishable_"):
                raise RuntimeError("Set API_SUPABASE_PUBLISHABLE_KEY to a publishable project key.")
        if "*" in config.cors_origins:
            raise RuntimeError("Configure exact browser origins, not a wildcard.")
        if any(
            model.partition("/")[0] not in {"openai", "anthropic"}
            for model in config.allowed_models
        ):
            raise RuntimeError("The BYOK API currently supports OpenAI and Anthropic models.")
        config.data_dir.mkdir(parents=True, exist_ok=True)
        # One worker/replica owns this directory, including across container PID reuse.
        with (config.data_dir / ".worker.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("Run exactly one API worker per data directory.") from exc
            for path in config.data_dir.glob("*.sqlite3"):
                with History(path).connection() as db:
                    db.execute(
                        "UPDATE runs SET status='Interrupted',ended=? WHERE status='Running'",
                        (time.time(),),
                    )
            with (
                httpx.Client(timeout=10, transport=auth_transport) as auth_client,
                ThreadPoolExecutor(max_workers=config.max_concurrent_runs) as executor,
            ):
                app.state.auth_client = auth_client
                app.state.executor = executor
                yield

    app = FastAPI(title="Equity Research API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def private_responses(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        # Default validation errors can echo raw credential fields and malformed JSON.
        return JSONResponse(
            status_code=422, content={"detail": "Invalid request body or parameters."}
        )

    def identity(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> str:
        if config.auth_mode == "demo":
            return "local-demo"
        if credentials is None or len(credentials.credentials) > 8192:
            raise HTTPException(401, "Sign in to continue.", headers={"WWW-Authenticate": "Bearer"})
        try:
            response = app.state.auth_client.get(
                config.supabase_url.rstrip("/") + "/auth/v1/user",
                headers={
                    "Authorization": f"Bearer {credentials.credentials}",
                    "apikey": config.supabase_publishable_key.get_secret_value(),
                },
            )
        except httpx.HTTPError:
            raise HTTPException(503, "Sign-in service is temporarily unavailable.") from None
        if response.status_code == 429 or response.status_code >= 500:
            raise HTTPException(503, "Sign-in service is temporarily unavailable.")
        if response.status_code != 200:
            raise HTTPException(401, "Sign in again.", headers={"WWW-Authenticate": "Bearer"})
        try:
            user = response.json()
            if user.get("is_anonymous") or user.get("role") != "authenticated":
                raise ValueError("A signed-in user is required")
            subject = str(UUID(user["id"]))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise HTTPException(401, "Invalid sign-in response.") from None
        return sha256(f"{config.supabase_url.rstrip('/')}\n{subject}".encode()).hexdigest()

    def history_for(owner: str) -> History:
        # Each user's daily budget and history have their own database.
        return History(config.data_dir / f"{owner}.sqlite3", workspace=owner)

    def submit(owner, request, architecture, body=None, demo=None):
        if not slots.acquire(blocking=False):
            raise HTTPException(
                429, "Research capacity is busy. Try again shortly.", headers={"Retry-After": "10"}
            )
        try:
            settings = Settings(api_base=None)
            limits = AppLimits()
            tracer = ResearchTrace()  # API research does not enable hosted tracing.
            if body is not None:
                settings = settings.model_copy(update={"model": body.model})
                tracer.protect_secrets(
                    body.api_key.get_secret_value(),
                    body.tavily_api_key.get_secret_value() if body.tavily_api_key else "",
                )
                if not settings.sec_user_agent.strip():
                    raise HTTPException(503, "The operator must configure an SEC contact identity.")
                try:
                    rates(settings, limits)
                except BudgetExceeded:
                    raise HTTPException(
                        503, "The operator must configure this model's pricing."
                    ) from None
            history = history_for(owner)
            try:
                run_id = history.start(tracer.redact(request), architecture, bool(demo))
            except ActiveRun:
                raise HTTPException(
                    409, "A research run is already active for this user."
                ) from None
            tracer.record = partial(history.record, run_id)

            def execute():
                try:
                    if demo:
                        result = run_research(request, settings, architecture, False, tracer, demo)
                    else:
                        result = execute_live(body, settings, history, run_id, tracer, limits)
                    history.finish(run_id, ResearchResult.model_validate(tracer.redact(result)))
                except Exception:  # noqa: BLE001 - do not persist provider exceptions with keys
                    history.fail(
                        run_id, "Research failed. Check your credentials, limits and request."
                    )
                finally:
                    slots.release()

            try:
                app.state.executor.submit(execute)
            except RuntimeError:
                history.fail(run_id, "The server is shutting down. Submit again after restart.")
                raise HTTPException(503, "The server is shutting down.") from None
            return {"id": run_id, "status": "Running"}
        except BaseException:
            slots.release()
            raise

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/v1/me")
    def me(owner: Annotated[str, Depends(identity)]):
        return {"id": owner, "demo_only": config.auth_mode == "demo"}

    @app.get("/v1/models")
    def models(owner: Annotated[str, Depends(identity)]):
        return {"models": config.allowed_models if config.auth_mode != "demo" else []}

    @app.post("/v1/runs", status_code=202)
    def create_run(body: CreateRun, owner: Annotated[str, Depends(identity)]):
        if config.auth_mode == "demo":
            raise HTTPException(403, "Demo mode cannot run live research.")
        if body.model not in config.allowed_models:
            raise HTTPException(422, "Select an enabled model from /v1/models.")
        if not body.api_key.get_secret_value().strip():
            raise HTTPException(422, "Enter a provider API key.")
        if body.request.as_of > date.today() or any(not t.strip() for t in body.request.tickers):
            raise HTTPException(
                422, "Use nonempty tickers and a research date no later than today."
            )
        if excel_requested(body.request.question):
            raise HTTPException(422, "Workbook export is available in the local app only.")
        return submit(owner, body.request, body.architecture, body=body)

    @app.post("/v1/demo", status_code=202)
    def create_demo(owner: Annotated[str, Depends(identity)]):
        demo = demo_case()
        return submit(owner, demo.request, "workflow", demo=demo)

    @app.get("/v1/runs")
    def list_runs(
        owner: Annotated[str, Depends(identity)],
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        with history_for(owner).connection() as db:
            rows = db.execute(
                """SELECT id,started,ended,question,tickers,architecture,demo,status,route,
                   error,calls,tokens,partial,cost,unpriced FROM runs
                   WHERE workspace=? ORDER BY started DESC LIMIT ? OFFSET ?""",
                (owner, limit, offset),
            )
            return {"runs": [dict(row) for row in rows]}

    @app.get("/v1/runs/{run_id}")
    def get_run(run_id: UUID, owner: Annotated[str, Depends(identity)]):
        try:
            run, _ = history_for(owner).read(run_id.hex, include_spans=False)
        except LookupError:
            raise HTTPException(404, "Research run not found.") from None
        run.pop("workspace", None)
        run.pop("owner", None)
        run["result"] = json.loads(run["result"]) if run["result"] else None
        return run

    return app


app = create_app()
