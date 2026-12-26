"""Telemetry naming conventions, PII safeguards and provider setup."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (
    ConsoleMetricExporter,
    PeriodicExportingMetricReader,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

from ..config import Settings
from ..errors import InvalidOperationError


class TelemetryConventions:
    SERVICE_NAMESPACE = "memorywell"

    @staticmethod
    def service_name(fallback: str, configured_name: str | None = None) -> str:
        return (
            configured_name.strip()
            if configured_name is not None and configured_name.strip()
            else fallback
        )

    @staticmethod
    def service_version(assembly: Any = None) -> str:
        if assembly is not None and hasattr(assembly, "__version__"):
            version = assembly.__version__
            if isinstance(version, str) and version.strip():
                return version
        try:
            from importlib.metadata import PackageNotFoundError, version

            try:
                return version("memorywell-core")
            except PackageNotFoundError:
                return "0.1.0"
        except Exception:
            return "unknown"

    @staticmethod
    def environment_name(*configured: str | None) -> str:
        for candidate in configured:
            if candidate is not None and candidate.strip():
                return candidate.strip()
        return "unknown"

    @staticmethod
    def sampling_ratio(raw: str | None, fallback: float = 1.0) -> float:
        if raw is None:
            return fallback
        try:
            parsed = float(raw)
        except ValueError:
            return fallback
        if math.isnan(parsed):
            return fallback
        return max(0.0, min(1.0, parsed))

    @staticmethod
    def resource_attributes(
        service_name: str, service_version: str, environment: str
    ) -> dict[str, str]:
        return {
            "service.namespace": TelemetryConventions.SERVICE_NAMESPACE,
            "service.name": service_name,
            "service.version": service_version,
            "deployment.environment": environment,
        }


class TelemetrySafeguards:
    SENSITIVE_KEY_FRAGMENTS = (
        "prompt",
        "token",
        "secret",
        "password",
        "api_key",
        "apikey",
        "authorization",
        "content",
        "body",
        "text",
        "alias",
        "email",
        "phone",
        "author",
        "question",
        "query",
        "transcript",
        "audio",
        "cookie",
    )

    @staticmethod
    def is_sensitive_key(key: str | None) -> bool:
        if key is None or not key.strip():
            return True
        normalized = key.lower()
        return any(
            fragment in normalized for fragment in TelemetrySafeguards.SENSITIVE_KEY_FRAGMENTS
        )

    @staticmethod
    def filter_attributes(
        attributes: Mapping[str, object | None],
    ) -> dict[str, object | None]:
        return {
            key: value
            for key, value in attributes.items()
            if not TelemetrySafeguards.is_sensitive_key(key)
        }

    @staticmethod
    def safe_value(key: str | None, value: object | None) -> str:
        if TelemetrySafeguards.is_sensitive_key(key):
            return "[redacted]"
        if value is None:
            return ""
        return str(value)


@dataclass
class TelemetrySetup:
    tracer_provider: TracerProvider
    meter_provider: MeterProvider


def _setting(config: Settings, key: str) -> str | None:
    return config.get(key)


def _validate_endpoint(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    parsed = urlparse(raw.strip())
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return raw.strip()
    return None


def _exporters(
    config: Settings,
) -> tuple[list[Any], list[Any]]:
    app_insights = _setting(config, "APPLICATIONINSIGHTS_CONNECTION_STRING")
    if app_insights is not None and app_insights.strip():
        from azure.monitor.opentelemetry.exporter import (
            AzureMonitorMetricExporter,
            AzureMonitorTraceExporter,
        )

        return (
            [AzureMonitorTraceExporter(connection_string=app_insights)],
            [AzureMonitorMetricExporter(connection_string=app_insights)],
        )
    endpoint = _validate_endpoint(_setting(config, "OTEL_EXPORTER_OTLP_ENDPOINT"))
    if endpoint is not None:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import (
            OTLPMetricExporter,
        )
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )

        return (
            [OTLPSpanExporter(endpoint=endpoint)],
            [OTLPMetricExporter(endpoint=endpoint)],
        )
    console_export = (_setting(config, "OTEL_CONSOLE_EXPORT") or "").strip().lower()
    if console_export in {"1", "true", "yes"}:
        return ([ConsoleSpanExporter()], [ConsoleMetricExporter()])
    return ([], [])


def setup_telemetry(
    settings: Settings | Mapping[str, str | None] | None,
    fallback_service_name: str,
    service_version: str | None = None,
) -> TelemetrySetup:
    config = settings if isinstance(settings, Settings) else Settings(settings)
    service_name = TelemetryConventions.service_name(
        fallback_service_name, _setting(config, "OTEL_SERVICE_NAME")
    )
    version = service_version or TelemetryConventions.service_version()
    environment = TelemetryConventions.environment_name(
        _setting(config, "DEPLOYMENT_ENVIRONMENT"),
        _setting(config, "AZURE_FUNCTIONS_ENVIRONMENT"),
        _setting(config, "AZURE_FUNCTIONS_ENVIRONMENT"),
    )
    ratio = TelemetryConventions.sampling_ratio(_setting(config, "OTEL_TRACES_SAMPLER_ARG"))
    attributes = TelemetryConventions.resource_attributes(service_name, version, environment)
    resource = Resource.create(attributes)
    tracer_provider = TracerProvider(
        sampler=ParentBased(TraceIdRatioBased(ratio)), resource=resource
    )
    span_exporters, metric_exporters = _exporters(config)
    for exporter in span_exporters:
        tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
    readers = [PeriodicExportingMetricReader(exporter) for exporter in metric_exporters]
    meter_provider = MeterProvider(resource=resource, metric_readers=readers)
    return TelemetrySetup(tracer_provider, meter_provider)


def ensure_telemetry_configured(
    settings: Settings | Mapping[str, str | None] | None,
    fallback_service_name: str,
) -> TelemetrySetup:
    try:
        return setup_telemetry(settings, fallback_service_name)
    except Exception as error:
        raise InvalidOperationError(f"Telemetry setup failed: {error}") from error
