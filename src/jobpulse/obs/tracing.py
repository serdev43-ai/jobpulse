"""Langfuse tracing that disappears when it is not configured.

Why a wrapper instead of calling the SDK everywhere:

* **No-op by default.** Without `LANGFUSE_PUBLIC_KEY` + `LANGFUSE_SECRET_KEY` nothing is imported
  or exported, spans cost one `nullcontext`, and `trace_id` is None. Tests and CI run this way.
  `core.llm_calls` records every call either way, so tracing is never the only record.
* **PII.** Every input/output/metadata value passes through `clean.pii.redact` on its way out
  (the SDK's `mask` hook). Texts reaching here are already redacted; this is the second fence.
* **Size.** Strings are cut to `MAX_CHARS` so a trace never carries a full vacancy description
  to a third-party service; ids, versions and counts are what makes a trace useful.
* **One place to pin the SDK API** (langfuse 5.x, OpenTelemetry-based).

Usage::

    tracer = get_tracer()
    with tracer.span("rag_request", input={"question": q}, metadata={...}) as root:
        with tracer.span("retrieve_vector", as_type="retriever") as s:
            s.update(output={"hits": 8})
        trace_id = root.trace_id      # stored in core.llm_calls.trace_id
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any, Literal

from jobpulse.clean.pii import redact
from jobpulse.config import Settings, get_settings
from jobpulse.logging import get_logger

log = get_logger(__name__)

MAX_CHARS = 1200
ObservationType = Literal["span", "generation", "retriever", "embedding", "evaluator", "tool"]


def mask(*, data: Any, **_: Any) -> Any:
    """Redact PII and cap string sizes, recursively (Langfuse `mask` callback)."""
    if isinstance(data, str):
        text = redact(data)
        return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + "…"
    if isinstance(data, Mapping):
        return {k: mask(data=v) for k, v in data.items()}
    if isinstance(data, list | tuple):
        return [mask(data=v) for v in data]
    return data


class Span:
    """What a `with tracer.span(...)` block yields; safe to use when tracing is off."""

    def __init__(self, observation: Any | None = None) -> None:
        self._obs = observation

    @property
    def trace_id(self) -> str | None:
        return None if self._obs is None else str(self._obs.trace_id)

    @property
    def id(self) -> str | None:
        return None if self._obs is None else str(self._obs.id)

    def update(self, **fields: Any) -> None:
        """Forward to the SDK observation (`output`, `metadata`, `usage_details`, `model`, …)."""
        if self._obs is not None:
            self._obs.update(**fields)


class Tracer:
    """Thin facade over a Langfuse client; `client=None` means tracing is disabled."""

    def __init__(self, client: Any | None = None) -> None:
        self.client = client

    @property
    def enabled(self) -> bool:
        return self.client is not None

    @contextmanager
    def span(
        self,
        name: str,
        *,
        as_type: ObservationType = "span",
        input: Any | None = None,
        metadata: Mapping[str, Any] | None = None,
        model: str | None = None,
    ) -> Iterator[Span]:
        if self.client is None:
            yield Span()
            return
        kwargs: dict[str, Any] = {"name": name, "as_type": as_type}
        if input is not None:
            kwargs["input"] = input
        if metadata is not None:
            kwargs["metadata"] = dict(metadata)
        if model is not None:
            kwargs["model"] = model
        with self.client.start_as_current_observation(**kwargs) as obs:
            yield Span(obs)

    def score(
        self,
        trace_id: str | None,
        name: str,
        value: float,
        *,
        comment: str | None = None,
    ) -> None:
        """Attach a numeric eval score to a trace (no-op without a trace)."""
        if self.client is None or trace_id is None:
            return
        self.client.create_score(
            name=name, value=float(value), trace_id=trace_id, data_type="NUMERIC", comment=comment
        )

    def flush(self) -> None:
        if self.client is not None:
            self.client.flush()


def build_tracer(settings: Settings | None = None, **client_kwargs: Any) -> Tracer:
    """Tracer from settings; extra kwargs (span_exporter, tracer_provider) are for tests."""
    s = settings or get_settings()
    if not s.langfuse_enabled:
        return Tracer(None)
    from langfuse import Langfuse

    public_key, secret_key = s.langfuse_public_key, s.langfuse_secret_key
    if public_key is None or secret_key is None:  # pragma: no cover - guarded by langfuse_enabled
        return Tracer(None)
    client = Langfuse(
        public_key=public_key.get_secret_value(),
        secret_key=secret_key.get_secret_value(),
        base_url=s.langfuse_host,
        environment=s.langfuse_environment,
        mask=mask,
        **client_kwargs,
    )
    log.info("tracing_enabled", host=s.langfuse_host, environment=s.langfuse_environment)
    return Tracer(client)


_tracer: Tracer | None = None


def get_tracer() -> Tracer:
    """Process-wide tracer, built on first use."""
    global _tracer
    if _tracer is None:
        _tracer = build_tracer()
    return _tracer


def set_tracer(tracer: Tracer | None) -> None:
    """Swap the process-wide tracer (tests; None = rebuild from settings on next use)."""
    global _tracer
    _tracer = tracer
