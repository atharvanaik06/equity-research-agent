"""Optional LangSmith tracing with one trace per research execution."""

import logging
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4

from langsmith import Client, agent_address
from langsmith.run_trees import RunTree
from pydantic import BaseModel

logger = logging.getLogger(__name__)
_SECRET_FIELDS = {
    "authorization",
    "headers",
    "api_key",
    "apikey",
    "x-api-key",
    "token",
    "password",
    "secret",
    "cookie",
    "access_token",
    "refresh_token",
    "sec_user_agent",
}
_SECRET_PATTERN = re.compile(
    r"(?i)\b(?:bearer\s+[A-Za-z0-9._~+/-]+|(?:sk-|lsv2_|tvly-)[A-Za-z0-9_-]{8,})"
)
_CREDENTIAL = re.compile(
    r"""(?i)(\b(?:api[-_]?key|access_token|refresh_token|token|signature|password|client_secret)["']?\s*[:=]\s*["']?)[^\s"'&,}]+"""
)


class TraceSpan:
    """Collect a span's result independently of the application's return value."""

    def __init__(self, active: bool = False):
        """Initialize the optional span's output and error fields."""
        self.active = active
        self.outputs: dict | None = None
        self.error: str | None = None

    def finish(self, outputs: dict, *, error: str | None = None) -> None:
        """Record outputs and any error for an active trace span."""
        if self.active:
            self.outputs = outputs
            self.error = error


class ResearchTrace:
    """Own a single trace tree and isolate its current parent in each thread."""

    def __init__(self, client: Client | None = None, project: str = "equity-research"):
        """Initialize run-level tracing context and secret-redaction values."""
        self.client = client
        self.record = None
        self._local_parent = ContextVar("local_parent", default=None)
        self.project = project
        self.address = None
        self.root: RunTree | None = None
        self.warnings: list[str] = []
        self._lock = Lock()
        self._parent: ContextVar[RunTree | None] = ContextVar("research_trace_parent", default=None)
        self._secrets = sorted(
            {
                value
                for key, value in os.environ.items()
                if (
                    key.endswith(("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD"))
                    or key == "RESEARCH_SEC_USER_AGENT"
                )
                and len(value) >= 6
            },
            key=len,
            reverse=True,
        )

    @classmethod
    def from_environment(cls) -> "ResearchTrace":
        """Configure optional LangSmith delivery using environment settings."""
        tracer = cls(project=os.getenv("LANGSMITH_PROJECT") or "equity-research")
        if os.getenv("LANGSMITH_TRACING", "").lower() not in {"true", "1", "yes"}:
            return tracer
        if not os.getenv("LANGSMITH_API_KEY"):
            tracer.warn("LangSmith tracing requested, but LANGSMITH_API_KEY is unset.")
            return tracer
        agent_id = os.getenv("LANGSMITH_AGENT_ID")
        environment = os.getenv("LANGSMITH_AGENT_ENVIRONMENT")
        if bool(agent_id) != bool(environment):
            tracer.warn("Set both LANGSMITH_AGENT_ID and LANGSMITH_AGENT_ENVIRONMENT.")
            return tracer
        try:
            if agent_id and environment:
                tracer.address = agent_address(agent_id, environment)
            tracer.client = Client(
                api_key=os.environ["LANGSMITH_API_KEY"],
                timeout_ms=5000,
                auto_batch_tracing=True,
                tracing_error_callback=lambda exc: tracer.warn(
                    f"LangSmith trace delivery failed ({type(exc).__name__})."
                ),
            )
        except Exception as exc:  # noqa: BLE001 - observability must not stop research
            tracer.warn(f"LangSmith tracing could not start ({type(exc).__name__}).")
        return tracer

    @property
    def trace_id(self) -> str | None:
        """Return the root trace ID when a trace has been created."""
        return str(self.root.id) if self.root else None

    def warn(self, message: str) -> None:
        """Record a distinct observability warning without interrupting research."""
        with self._lock:
            if message not in self.warnings:
                self.warnings.append(message)
                logger.warning(message)

    def protect_secrets(self, *values: str) -> None:
        """Register request-scoped credentials before recording any input or output."""
        self._secrets = sorted(set(self._secrets).union(filter(None, values)), key=len, reverse=True)

    def redact(self, value: Any) -> Any:
        """Recursively prepare trace data and mask configured secrets."""
        if isinstance(value, BaseModel):
            return self.redact(value.model_dump(mode="json"))
        if isinstance(value, dict):
            return {
                key: "[REDACTED]"
                if str(key).lower() in _SECRET_FIELDS
                or str(key).lower().endswith(("_api_key", "_secret", "_password"))
                else self.redact(item)
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple, set)):
            return [self.redact(item) for item in value]
        if isinstance(value, Path):
            return value.name
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, str):
            for secret in self._secrets:
                value = value.replace(secret, "[REDACTED]")
            value = _SECRET_PATTERN.sub("[REDACTED]", value)
            return _CREDENTIAL.sub(r"\1[REDACTED]", value)
        return value

    def _publish(self, span_id, **values):
        """Keep local observability failures separate from research failures."""
        try:
            self.record(span_id, **self.redact(values))
        except Exception as exc:  # noqa: BLE001 - optional recorder boundary
            self.warn(f"Local trace event unavailable ({type(exc).__name__}).")

    @contextmanager
    def span(self, name: str, *, inputs: dict, run_type: str = "chain", metadata=None):
        """Mirror nested calls locally, including when hosted tracing is disabled."""
        if self.record is None:
            with self._hosted(name, inputs=inputs, run_type=run_type, metadata=metadata) as span:
                yield span
            return
        span_id = uuid4().hex
        parent = self._local_parent.get()
        self._publish(span_id, name=name, parent=parent, kind=run_type, inputs=inputs)
        token = self._local_parent.set(span_id)
        try:
            with self._hosted(name, inputs=inputs, run_type=run_type, metadata=metadata) as span:
                span.active = True
                try:
                    yield span
                except BaseException as exc:
                    span.error = f"{type(exc).__name__}: {exc}"
                    raise
                finally:
                    self._publish(span_id, outputs=span.outputs, error=span.error)
        finally:
            self._local_parent.reset(token)

    @contextmanager
    def _hosted(
        self,
        name: str,
        *,
        inputs: dict,
        run_type: str = "chain",
        metadata: dict | None = None,
    ):
        """Capture input, output and failures without making tracing a dependency of research."""
        if self.client is None:
            yield TraceSpan()
            return
        try:
            parent = self._parent.get() or self.root
            safe_inputs = self.redact(inputs)
            extra = {"metadata": self.redact(metadata or {})}
            if parent is None:
                run = RunTree(
                    name=name,
                    run_type=run_type,
                    inputs=safe_inputs,
                    extra=extra,
                    project_name=self.project if self.address is None else None,
                    address=self.address,
                    ls_client=self.client,
                )
            else:
                run = parent.create_child(name, run_type=run_type, inputs=safe_inputs, extra=extra)
            run.post()
            if self.root is None:
                self.root = run
        except Exception as exc:  # noqa: BLE001 - SDK boundary
            self.warn(f"LangSmith span creation failed ({type(exc).__name__}).")
            if self.root is None:
                self.client = None
            yield TraceSpan()
            return

        token = self._parent.set(run)
        span = TraceSpan(active=True)
        try:
            yield span
        except BaseException as exc:
            span.error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self._parent.reset(token)
            try:
                run.end(outputs=self.redact(span.outputs), error=self.redact(span.error))
                run.patch()
            except Exception as exc:  # noqa: BLE001 - SDK boundary
                self.warn(f"LangSmith span completion failed ({type(exc).__name__}).")

    def flush(self) -> None:
        """Wait briefly for queued trace delivery and record delivery failures."""
        if self.client is not None:
            try:
                self.client.flush(timeout=5)
            except Exception as exc:  # noqa: BLE001 - SDK boundary
                self.warn(f"LangSmith trace flush failed ({type(exc).__name__}).")
