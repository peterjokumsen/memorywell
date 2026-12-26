from memorywell_core.services import (
    TelemetryConventions,
    TelemetrySafeguards,
    setup_telemetry,
)


def test_telemetry_extension_configures_export_modes() -> None:
    for connection_string, otlp_endpoint, console_export in [
        ("InstrumentationKey=00000000-0000-0000-0000-000000000000", None, None),
        (None, "https://otlp.example.com", None),
        (None, None, "1"),
        (None, None, None),
    ]:
        config = {
            "APPLICATIONINSIGHTS_CONNECTION_STRING": connection_string,
            "OTEL_EXPORTER_OTLP_ENDPOINT": otlp_endpoint,
            "OTEL_CONSOLE_EXPORT": console_export,
            "OTEL_SERVICE_NAME": "telemetry-test",
            "DEPLOYMENT_ENVIRONMENT": "test",
            "OTEL_TRACES_SAMPLER_ARG": "0.5",
        }
        setup = setup_telemetry(config, "fallback-service")
        assert setup.tracer_provider is not None
        assert setup.meter_provider is not None


def test_conventions_provide_consistent_resource_attributes() -> None:
    assert TelemetryConventions.service_name("memorywell-functions", None) == "memorywell-functions"
    assert (
        TelemetryConventions.service_name("memorywell-functions", " custom-service ")
        == "custom-service"
    )
    assert TelemetryConventions.environment_name(None, "prod") == "prod"
    assert TelemetryConventions.environment_name() == "unknown"
    assert TelemetryConventions.sampling_ratio("0.25") == 0.25
    assert TelemetryConventions.sampling_ratio("not-a-number") == 1.0
    assert TelemetryConventions.sampling_ratio("5") == 1.0
    assert TelemetryConventions.sampling_ratio("-2") == 0.0
    assert TelemetryConventions.service_version().strip()
    attributes = TelemetryConventions.resource_attributes("memorywell-api", "1.2.3", "dev")
    assert attributes == {
        "service.namespace": "memorywell",
        "service.name": "memorywell-api",
        "service.version": "1.2.3",
        "deployment.environment": "dev",
    }


def test_safeguards_drop_sensitive_attribute_keys_and_redact_values() -> None:
    for key in (
        "prompt",
        "api_token",
        "secret",
        "password",
        "memory_content",
        "body_text",
        "alias",
        "email",
        "question",
        "query",
        "transcript",
        "audio_seconds",
    ):
        assert TelemetrySafeguards.is_sensitive_key(key), key
    for key in ("service.name", "status", "duration_ms", "method", "agent", "model"):
        assert not TelemetrySafeguards.is_sensitive_key(key), key
    filtered = TelemetrySafeguards.filter_attributes(
        {
            "service.name": "memorywell-api",
            "status": 200,
            "prompt": "private prompt",
            "token": "secret-token",
            "alias": "Nana",
        }
    )
    assert filtered == {"service.name": "memorywell-api", "status": 200}
    assert TelemetrySafeguards.safe_value("api_key", "abc") == "[redacted]"
    assert TelemetrySafeguards.safe_value("status", 200) == "200"
