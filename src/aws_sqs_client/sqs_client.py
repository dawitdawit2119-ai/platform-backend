import aioboto3
import json
import os
from typing import Dict, Any, Optional, List
from contextlib import asynccontextmanager
from fastapi import Depends
import asyncio
from dataclasses import dataclass
from datetime import datetime

from src.core.settings.settings import settings
@dataclass
class SQSMessage:
    """Structured message wrapper"""
    message_id: str
    body: Dict[str, Any]
    receipt_handle: Optional[str] = None
    attributes: Optional[Dict[str, Any]] = None
    message_attributes: Optional[Dict[str, Any]] = None
    published_at: Optional[datetime] = None

class AwsSQSClient:
    """Async AWS SQS client (QUEUE_BACKEND=sqs)"""
    
    def __init__(self, session: aioboto3.Session = None):
        self.session = session or aioboto3.Session()
        self._client = None
        self._queue_url = settings.SQS_QUEUE_URL
        
    async def __aenter__(self):
        await self.connect()
        return self
        
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()
        
    async def connect(self):
        """Establish SQS connection"""
        # In Lambda, use IAM role credentials (don't pass explicit credentials)
        client_kwargs = {
            'service_name': 'sqs',
            'region_name': settings.AWS_REGION,
        }
        
        # Only use explicit credentials when NOT in Lambda environment
        if not os.environ.get('AWS_LAMBDA_FUNCTION_NAME'):
            if settings.aws_access_key_id and settings.aws_secret_access_key:
                client_kwargs['aws_access_key_id'] = settings.aws_access_key_id
                client_kwargs['aws_secret_access_key'] = settings.aws_secret_access_key
        
        self._client = await self.session.client(**client_kwargs).__aenter__()
        
    async def close(self):
        """Close SQS connection"""
        if self._client:
            await self._client.__aexit__(None, None, None)
            
    async def publish_message(
        self, 
        message_body: Dict[str, Any],
        message_attributes: Optional[Dict[str, Any]] = None,
        delay_seconds: int = 0
    ) -> Dict[str, Any]:
        """Publish message to SQS with retry logic"""
        try:
            response = await self._client.send_message(
                QueueUrl=self._queue_url,
                MessageBody=json.dumps(message_body),
                MessageAttributes=message_attributes or {},
                DelaySeconds=delay_seconds
            )
            return {
                "message_id": response['MessageId'],
                "md5_of_message_body": response['MD5OfMessageBody'],
                "success": True
            }
        except Exception as e:
            # Add retry logic here if needed
            raise
            
    async def publish_batch(
        self, 
        messages: List[Dict[str, Any]],
        message_attributes: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """Publish batch of messages (max 10)"""
        entries = []
        
        for i, message in enumerate(messages):
            entry = {
                'Id': str(i),
                'MessageBody': json.dumps(message),
            }
            
            if message_attributes and i < len(message_attributes):
                entry['MessageAttributes'] = message_attributes[i]
                
            entries.append(entry)
            
        response = await self._client.send_message_batch(
            QueueUrl=self._queue_url,
            Entries=entries
        )
        
        return {
            "successful": response.get('Successful', []),
            "failed": response.get('Failed', []),
            "total_sent": len(entries)
        }
        
    async def receive_messages(
        self,
        max_messages: Optional[int] = None,
        wait_time_seconds: Optional[int] = None,
        visibility_timeout: Optional[int] = None
    ) -> List[SQSMessage]:
        """Receive messages from SQS"""
        response = await self._client.receive_message(
            QueueUrl=self._queue_url,
            MaxNumberOfMessages=max_messages or settings.SQS_MAX_NUMBER_OF_MESSAGES,
            WaitTimeSeconds=wait_time_seconds or settings.SQS_WAIT_TIME_SECONDS,
            VisibilityTimeout=visibility_timeout or settings.SQS_VISIBILITY_TIMEOUT,
            MessageAttributeNames=['All'],
            AttributeNames=['All']
        )
        
        messages = []
        for msg in response.get('Messages', []):
            try:
                body = json.loads(msg['Body'])
            except json.JSONDecodeError:
                body = {'raw_body': msg['Body']}
                
            messages.append(SQSMessage(
                message_id=msg['MessageId'],
                body=body,
                receipt_handle=msg['ReceiptHandle'],
                attributes=msg.get('Attributes', {}),
                message_attributes=msg.get('MessageAttributes', {}),
                published_at=datetime.fromtimestamp(
                    int(msg.get('Attributes', {}).get('SentTimestamp', 0)) / 1000
                ) if msg.get('Attributes', {}).get('SentTimestamp') else None
            ))
            
        return messages
        
    async def delete_message(self, receipt_handle: str) -> bool:
        """Delete processed message"""
        try:
            await self._client.delete_message(
                QueueUrl=self._queue_url,
                ReceiptHandle=receipt_handle
            )
            return True
        except Exception:
            return False
            
    async def change_visibility(
        self, 
        receipt_handle: str, 
        visibility_timeout: int
    ) -> bool:
        """Change message visibility timeout"""
        try:
            await self._client.change_message_visibility(
                QueueUrl=self._queue_url,
                ReceiptHandle=receipt_handle,
                VisibilityTimeout=visibility_timeout
            )
            return True
        except Exception:
            return False


class SQSClient:
    """
    Job queue client used by the whole app. The name predates self-hosting: it delegates to
    the PostgreSQL queue (QUEUE_BACKEND=postgres, default) or AWS SQS (QUEUE_BACKEND=sqs).
    """

    def __init__(self, session: aioboto3.Session = None):
        if settings.queue_backend == "sqs":
            self._backend = AwsSQSClient(session)
        else:
            from src.job_queue.postgres_queue import PostgresQueueClient
            self._backend = PostgresQueueClient()

    async def __aenter__(self):
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()

    async def connect(self):
        await self._backend.connect()

    async def close(self):
        await self._backend.close()

    async def publish_message(
        self,
        message_body: Dict[str, Any],
        message_attributes: Optional[Dict[str, Any]] = None,
        delay_seconds: int = 0
    ) -> Dict[str, Any]:
        return await self._backend.publish_message(message_body, message_attributes, delay_seconds)

    async def publish_batch(
        self,
        messages: List[Dict[str, Any]],
        message_attributes: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        return await self._backend.publish_batch(messages, message_attributes)

    async def receive_messages(self, *args, **kwargs) -> List[SQSMessage]:
        return await self._backend.receive_messages(*args, **kwargs)

    async def delete_message(self, receipt_handle: str) -> bool:
        return await self._backend.delete_message(receipt_handle)

    async def change_visibility(self, receipt_handle: str, visibility_timeout: int) -> bool:
        return await self._backend.change_visibility(receipt_handle, visibility_timeout)
