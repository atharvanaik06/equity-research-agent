import math
import time
from contextlib import nullcontext
from threading import Lock

import httpx

from equity_research.models import ModelCall
from equity_research.tracing import ResearchTrace, TraceSpan


class BudgetExceeded(RuntimeError):
    # Signals an exhausted research deadline or model-token allowance.
    pass


class RunBudget:
    """Share a deadline and model-token allowance across the research stages."""

    def __init__(self, seconds: float, tokens: int, tracer: ResearchTrace | None = None):
        """Initialize the shared deadline, token allowance and trace context."""
        self.deadline = time.monotonic() + seconds
        self.token_limit = tokens
        self.tokens_used = 0
        self.calls: list[ModelCall] = []
        self.tracer = tracer
        self._lock = Lock()

    def remaining(self) -> float:
        """Return the time available or raise when the deadline has expired."""
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise BudgetExceeded("Research time budget exhausted.")
        return remaining

    def reserve(self, tokens: int) -> None:
        """Reserve estimated model tokens before starting a call."""
        self.remaining()
        with self._lock:
            if self.tokens_used + tokens > self.token_limit:
                raise BudgetExceeded("Research model-token budget exhausted.")
            self.tokens_used += tokens

    def record(self, call: ModelCall, reserved: int) -> None:
        """Store the model-call record and reconcile reserved tokens with actual usage."""
        with self._lock:
            self.calls.append(call)
            if call.prompt_tokens is not None and call.completion_tokens is not None:
                self.tokens_used += call.prompt_tokens + call.completion_tokens - reserved


def trace_call(budget: RunBudget | None, name: str, **kwargs):
    """Return an optional trace span for a budgeted operation."""
    if budget and budget.tracer:
        return budget.tracer.span(name, **kwargs)
    return nullcontext(TraceSpan())


def _retry_http(exc: httpx.HTTPError, attempt: int, budget: RunBudget | None) -> bool:
    """Apply a bounded retry delay for transient HTTP errors and honor the research deadline."""
    retryable = isinstance(exc, httpx.TransportError) or (
        isinstance(exc, httpx.HTTPStatusError)
        and exc.response.status_code in {408, 429, 500, 502, 503, 504}
    )
    if attempt or not retryable:
        return False
    delay = 0.5
    if isinstance(exc, httpx.HTTPStatusError):
        try:
            retry_after = float(exc.response.headers.get("Retry-After", "0.5"))
            if math.isfinite(retry_after):
                delay = max(delay, retry_after)
        except ValueError:
            pass
    if delay > 30 or (budget and delay >= budget.remaining()):
        return False
    time.sleep(delay)
    return True


class RateLimiter:
    """Space external HTTP requests safely across concurrent research threads."""

    def __init__(self, requests_per_second: float):
        """Set the allowed request rate and initialize thread-safe scheduling."""
        self.interval = 1 / requests_per_second
        self.next_request = 0.0
        self.lock = Lock()

    def wait(self, budget: RunBudget | None) -> None:
        """Wait for the next request slot within the shared research deadline."""
        with self.lock:
            delay = max(0, self.next_request - time.monotonic())
            if budget and delay >= budget.remaining():
                raise BudgetExceeded("Research time budget exhausted before data request.")
            if delay:
                time.sleep(delay)
            self.next_request = time.monotonic() + self.interval


def fetch_json(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    budget: RunBudget | None = None,
    limiter: RateLimiter | None = None,
    **kwargs,
) -> dict:
    """Retry transient HTTP failures once and require a JSON object."""
    for attempt in range(2):
        try:
            if limiter:
                limiter.wait(budget)
            timeout = min(30, budget.remaining()) if budget else 30
            name = (
                "Tavily search"
                if url.startswith("https://api.tavily.com/")
                else ("SEC request" if ".sec.gov/" in url else "HTTP request")
            )
            with trace_call(
                budget,
                name,
                run_type="tool",
                inputs={
                    "method": method,
                    "url": url,
                    "attempt": attempt + 1,
                    "request_json": kwargs.get("json"),
                },
            ) as span:
                response = client.request(method, url, timeout=timeout, **kwargs)
                summary = {
                    "status_code": response.status_code,
                    "response_bytes": len(response.content),
                }
                span.finish(summary)
                response.raise_for_status()
                if budget:
                    budget.remaining()
                data = response.json()
                if not isinstance(data, dict):
                    raise TypeError("Expected a JSON object.")
                if span.active:
                    # Keep the external request visible without duplicating large filings or pages.
                    summary["response_keys"] = list(data)[:50]
                    if "cik" in data:
                        summary["cik"] = data["cik"]
                        summary["entity_name"] = data.get("entityName") or data.get("name")
                    if isinstance(data.get("results"), list):
                        summary["results"] = [
                            {
                                key: item.get(key)
                                for key in ("url", "title", "score", "published_date")
                            }
                            for item in data["results"][:10]
                            if isinstance(item, dict)
                        ]
                    summary["response_summary"] = (
                        "Selected evidence is recorded in the researcher output."
                    )
                    span.finish(summary)
                return data
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            if not _retry_http(exc, attempt, budget):
                raise
    raise RuntimeError("HTTP request attempts exhausted.")


def fetch_filing_html(
    client: httpx.Client,
    url: str,
    *,
    user_agent: str,
    budget: RunBudget | None,
    limiter: RateLimiter,
) -> str:
    """Stream a SEC filing within the shared deadline and a bounded response size."""
    max_bytes = 32 * 1024 * 1024
    for attempt in range(2):
        try:
            limiter.wait(budget)
            timeout = min(30, budget.remaining()) if budget else 30
            with (
                trace_call(
                    budget,
                    "SEC filing document",
                    run_type="tool",
                    inputs={"method": "GET", "url": url, "attempt": attempt + 1},
                ) as span,
                client.stream(
                    "GET", url, timeout=timeout, headers={"User-Agent": user_agent}
                ) as response,
            ):
                span.finish({"status_code": response.status_code})
                response.raise_for_status()
                content = bytearray()
                for chunk in response.iter_bytes():
                    if budget:
                        budget.remaining()
                    if len(content) + len(chunk) > max_bytes:
                        raise ValueError("SEC filing exceeds the document size limit.")
                    content.extend(chunk)
                span.finish({"status_code": response.status_code, "response_bytes": len(content)})
                return content.decode(response.encoding or "utf-8", errors="replace")
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            if not _retry_http(exc, attempt, budget):
                raise
    raise RuntimeError("Filing request attempts exhausted.")
