from __future__ import annotations

import src.load_secrets  # Must be first - loads Secrets Manager before settings init

import json
import uuid
from typing import Any
from typing import Dict

from aws_lambda_powertools.utilities.batch import AsyncBatchProcessor
from aws_lambda_powertools.utilities.batch import EventType
from aws_lambda_powertools.utilities.batch import async_process_partial_response
from aws_lambda_powertools.utilities.batch.exceptions import BatchProcessingError
from aws_lambda_powertools.utilities.batch.types import PartialItemFailureResponse
from aws_lambda_powertools.utilities.data_classes.sqs_event import SQSRecord
from aws_lambda_powertools.utilities.typing import LambdaContext
from opentelemetry import trace
from opentelemetry.trace import SpanKind, StatusCode

from src.core.app_logging import logger
from src.jobs import JOB_REGISTRY
from src.jobs import Job
from src.otel_setup import init_tracer_provider

processor = AsyncBatchProcessor(event_type=EventType.SQS, raise_on_entire_batch_failure=False)

_otel_provider = init_tracer_provider()
_tracer = trace.get_tracer("job-handler-dev", "1.0.0")


async def record_handler(record: SQSRecord) -> None:
    body = record.body
    if not body:
        logger.warning("Record missing body", extra={"record": record.raw_event})
        return

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        logger.exception("Unable to decode record body", extra={"body": body})
        return

    job_type = payload.get("job_type")
    data = payload.get("payload", {})
    job_cls = JOB_REGISTRY.get(job_type)

    if not job_cls:
        logger.error("Unknown job type: %s", job_type)
        return

    job: Job = job_cls()
    await job.run(data)


@logger.inject_lambda_context(clear_state=True)
def handler(event: Dict[str, Any], context: LambdaContext) -> PartialItemFailureResponse:
    """AWS Lambda entry point using AsyncBatchProcessor with OpenTelemetry tracing."""
    logger.set_correlation_id(context.aws_request_id if context else str(uuid.uuid4()))
    logger.append_keys(
        unstructured_event={
            "event": event,
            "context": context,
        }
    )
    logger.info("Job Lambda Invoked")

    with _tracer.start_as_current_span(
        "job-handler-dev.invocation",
        kind=SpanKind.CONSUMER,
        attributes={
            "faas.invocation_id": context.aws_request_id if context else "",
        },
    ) as span:
        try:
            result = async_process_partial_response(
                event=event,
                record_handler=record_handler,
                processor=processor,
                context=context,
            )
            span.set_status(StatusCode.OK)
            return result
        except BatchProcessingError as exc:
            span.record_exception(exc)
            span.set_status(StatusCode.ERROR, str(exc))
            logger.exception("Failed to process batch of records")
            raise
        finally:
            # Ensure spans are flushed before the runtime is frozen
            _otel_provider.force_flush(timeout_millis=5000)
