import os

from opentelemetry import trace, propagate
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.botocore import BotocoreInstrumentor
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.propagators.aws import AwsXRayPropagator
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.semconv.resource import ResourceAttributes


def init_tracer_provider() -> TracerProvider:
    """
    Configure OpenTelemetry SDK. Traces are exported only when OTEL_EXPORTER_OTLP_ENDPOINT
    is set (e.g. a self-hosted SigNoz: http://signoz-otel-collector:4318).

    This is called during cold start (module import) so the overhead
    happens once per execution environment.
    """
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if not endpoint:
        # Tracing is opt-in: without a collector endpoint spans are created but never exported
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
        return provider
    endpoint = endpoint.rstrip("/") + "/v1/traces"

    resource = Resource.create(
        {
            ResourceAttributes.SERVICE_NAME: os.getenv(
                "OTEL_SERVICE_NAME", "platform-backend"
            ),
            ResourceAttributes.CLOUD_PROVIDER: "aws",
            ResourceAttributes.CLOUD_PLATFORM: "aws_lambda",
            ResourceAttributes.FAAS_NAME: os.getenv(
                "AWS_LAMBDA_FUNCTION_NAME", "unknown"
            ),
            ResourceAttributes.FAAS_VERSION: os.getenv(
                "AWS_LAMBDA_FUNCTION_VERSION", "$LATEST"
            ),
        }
    )

    exporter = OTLPSpanExporter(endpoint=endpoint)

    provider = TracerProvider(resource=resource)
    provider.add_span_processor(
        BatchSpanProcessor(
            exporter,
            schedule_delay_millis=1000,
            max_export_batch_size=32,
            export_timeout_millis=5000,
        )
    )

    trace.set_tracer_provider(provider)
    propagate.set_global_textmap(AwsXRayPropagator())

    BotocoreInstrumentor().instrument()
    RequestsInstrumentor().instrument()

    return provider


def instrument_fastapi_app(app) -> None:
    """
    Attach FastAPI instrumentation to the given app.
    """
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    FastAPIInstrumentor.instrument_app(app)

