from types import SimpleNamespace
import boto3

from src.job_handler import handler
from src.core.settings.settings import settings
# -------------------------------------------------------
# AWS SQS CLIENT
# -------------------------------------------------------
sqs = boto3.client(
    "sqs",
    region_name="us-east-1",
    aws_access_key_id=settings.aws_access_key_id,
    aws_secret_access_key=settings.aws_secret_access_key,
)
QUEUE_URL = settings.SQS_QUEUE_URL

# -------------------------------------------------------
# POLL + PROCESS
# -------------------------------------------------------
def poll_and_process():
    """Continuously poll SQS and invoke the async Lambda locally."""
    while True:
        response = sqs.receive_message(
            QueueUrl=QUEUE_URL,
            MaxNumberOfMessages=10,
            VisibilityTimeout=30,
            WaitTimeSeconds=10,
            AttributeNames=["All"],
            MessageAttributeNames=["All"],
        )

        messages = response.get("Messages", [])
        if not messages:
            continue  # no messages yet, keep polling

        # Build Lambda-compatible SQS event
        event = {
            "Records": [
                {
                    "messageId": msg["MessageId"],
                    "receiptHandle": msg["ReceiptHandle"],
                    "body": msg["Body"],
                    "attributes": msg.get("Attributes", {}),
                    "messageAttributes": msg.get("MessageAttributes", {}),
                    "md5OfBody": msg.get("MD5OfBody", ""),
                    "eventSource": "aws:sqs",
                    "eventSourceARN": "arn:aws:sqs:us-east-1:577677738353021:job-queue-prod",
                    "awsRegion": "us-east-1",
                }
                for msg in messages
            ]
        }

        # Fake Lambda context
        context = SimpleNamespace(
            aws_request_id="local-test-id",
            function_name="local-job-lambda",
            invoked_function_arn="arn:aws:lambda:local:test",
            memory_limit_in_mb=512,
        )

        print(f"\n🚀 Invoking async Lambda for {len(messages)} message(s)")

        # ------------------------------
        # 🔥 RUN THE ASYNC HANDLER CORRECTLY
        # ------------------------------
        result = handler(event, context)

        print("✅ Result:", result)

        # ------------------------------
        # Delete messages after success
        # ------------------------------
        for msg in messages:
            sqs.delete_message(
                QueueUrl=QUEUE_URL,
                ReceiptHandle=msg["ReceiptHandle"],
            )


# -------------------------------------------------------
# ENTRY POINT
# -------------------------------------------------------
if __name__ == "__main__":
    print("👷 Local SQS job runner started (async, powertools-safe)")
    poll_and_process()
