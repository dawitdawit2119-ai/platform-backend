import json
from uuid import UUID
from pydantic import BaseModel
from typing import Any, Dict, Literal
from enum import Enum


class JobType(str, Enum):
    DISPATCH_SHIPMENT = "dispatch_shipment"


class DispatchShipmentPayload(BaseModel):
    shipment_id: UUID


class SQSMessageConsume(BaseModel):
    job_type: JobType
    payload: DispatchShipmentPayload

    # @classmethod
    # def from_sqs_message(cls, sqs_message: Dict[str, Any]) -> 'SQSMessageConsume':
    #     """
    #     Convert raw SQS message to SQSMessageConsume
    #     SQS message format: {"job_type": "...", "payload": {...}}
    #     """
    #     # SQS message body is a JSON string
    #     body = json.loads(sqs_message.get("body", "{}"))
        
    #     # Extract job_type and payload from the body
    #     return cls(
    #         job_type=body.get("job_type"),
    #         payload=body.get("payload")
    #     )
