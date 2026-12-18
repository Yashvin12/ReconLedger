"""OpenTelemetry gen_ai.* semantic conventions tracer + optional Langfuse integration."""
from __future__ import annotations

import contextlib
import time
from collections.abc import Iterator
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

from packages.db.config import get_settings
from packages.security.pii_redactor import redact_dict

_INITIALIZED = False


def init_telemetry() -> trace.Tracer:
    global _INITIALIZED
    settings = get_settings()
    if not _INITIALIZED:
        resource = Resource.create({"service.name": settings.otel_service_name})
        provider = TracerProvider(resource=resource)
        try:
            if settings.app_env != "test":
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

                http_ep = settings.otel_exporter_otlp_endpoint.replace(":4317", ":4318").rstrip("/")
                if not http_ep.endswith("/v1/traces"):
                    http_ep = f"{http_ep}/v1/traces"
                exporter = OTLPSpanExporter(endpoint=http_ep, timeout=2.0)
                provider.add_span_processor(BatchSpanProcessor(exporter))
        except Exception:
            if settings.app_env == "development":
                provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        trace.set_tracer_provider(provider)
        _INITIALIZED = True
    return trace.get_tracer(settings.otel_service_name)


@contextlib.contextmanager
def trace_gen_ai_span(
    span_name: str,
    *,
    model: str,
    tier: str,
    operation: str = "chat",
    tenant_id: str = "",
    thread_id: str = "",
    extra_attributes: dict[str, Any] | None = None,
) -> Iterator[trace.Span]:
    """Context manager emitting standard OpenTelemetry gen_ai.* attributes with PII redaction."""
    tracer = init_telemetry()
    start = time.perf_counter()
    with tracer.start_as_current_span(span_name) as span:
        span.set_attribute("gen_ai.system", model.split("/")[0] if "/" in model else "litellm")
        span.set_attribute("gen_ai.request.model", model)
        span.set_attribute("gen_ai.operation.name", operation)
        span.set_attribute("reconledger.model_tier", tier)
        if tenant_id:
            span.set_attribute("reconledger.tenant_id", tenant_id)
        if thread_id:
            span.set_attribute("reconledger.thread_id", thread_id)
        if extra_attributes:
            safe_attrs = redact_dict(extra_attributes)
            for k, v in safe_attrs.items():
                if isinstance(v, (str, int, float, bool)):
                    span.set_attribute(f"reconledger.{k}", v)
        try:
            yield span
        finally:
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            span.set_attribute("reconledger.latency_ms", elapsed_ms)
