
from typing import AsyncGenerator
import aioboto3
from src.aws_sqs_client.sqs_client import SQSClient

async def get_sqs_client() -> AsyncGenerator[SQSClient, None]:
    """Dependency for SQS client"""
    async with SQSClient() as client:
        yield client
        
# Alternative: Singleton client manager
class SQSClientManager:
    def __init__(self):
        self.session = aioboto3.Session()
        self._client_pool = []
        
    async def get_client(self) -> SQSClient:
        """Get client from pool or create new one"""
        if not self._client_pool:
            return SQSClient(self.session)
        return self._client_pool.pop()
        
    async def release_client(self, client: SQSClient):
        """Release client back to pool"""
        self._client_pool.append(client)
        
sqs_manager = SQSClientManager()

async def get_sqs_client_from_pool() -> AsyncGenerator[SQSClient, None]:
    """Dependency with connection pooling"""
    client = await sqs_manager.get_client()
    try:
        yield client
    finally:
        await sqs_manager.release_client(client)