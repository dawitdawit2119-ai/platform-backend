import asyncio
from typing import Callable, Awaitable, List, Optional, Dict, Any
import logging
from datetime import datetime

from src.aws_sqs_client.sqs_client import SQSClient, SQSMessage

logger = logging.getLogger(__name__)

class SQSProcessor:
    """Background message processor"""
    
    def __init__(
        self, 
        sqs_client: SQSClient,
        handler: Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]],
        max_concurrent: int = 5
    ):
        self.sqs_client = sqs_client
        self.handler = handler
        self.max_concurrent = max_concurrent
        self._running = False
        self._tasks = set()
        
    async def process_message(self, message: SQSMessage) -> bool:
        """Process single message with error handling"""
        try:
            # Process the message
            result = await self.handler(message.body)
            logger.info(f"Message {message.message_id} processed successfully")
            
            # Delete message from queue if processing successful
            if message.receipt_handle:
                await self.sqs_client.delete_message(message.receipt_handle)
                
            return True
            
        except Exception as e:
            logger.error(f"Error processing message {message.message_id}: {e}")
            
            # Option: Move to DLQ or retry logic
            # For now, just log and continue
            return False
            
    async def process_batch(self, messages: List[SQSMessage]):
        """Process batch of messages concurrently"""
        tasks = []
        for message in messages:
            task = asyncio.create_task(self.process_message(message))
            tasks.append(task)
            
        results = await asyncio.gather(*tasks, return_exceptions=True)
        return results
        
    async def start_consuming(self, poll_interval: int = 1):
        """Start consuming messages in background"""
        self._running = True
        
        while self._running:
            try:
                # Receive messages
                messages = await self.sqs_client.receive_messages()
                
                if messages:
                    # Process messages with concurrency control
                    semaphore = asyncio.Semaphore(self.max_concurrent)
                    
                    async def process_with_semaphore(msg):
                        async with semaphore:
                            return await self.process_message(msg)
                            
                    tasks = [asyncio.create_task(process_with_semaphore(msg)) 
                            for msg in messages]
                    
                    # Wait for all tasks to complete
                    await asyncio.gather(*tasks)
                    
                # Small delay before next poll
                await asyncio.sleep(poll_interval)
                
            except Exception as e:
                logger.error(f"Error in consumer loop: {e}")
                await asyncio.sleep(5)  # Backoff on error
                
    async def stop(self):
        """Stop the consumer"""
        self._running = False
        # Wait for existing tasks to complete
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)