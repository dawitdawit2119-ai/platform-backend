# main.py
from datetime import datetime
from typing import Optional, Dict, Any, List, Tuple
import json

from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel
from sqlalchemy import (
    create_engine,
    Column,
    Integer,
    String,
    DateTime,
    JSON,
    ForeignKey,
    event,
    inspect,
)
from sqlalchemy.orm import declarative_base, sessionmaker, Session, attributes
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from contextlib import contextmanager

from audit_main import AuditManager
from src.models.models import AuditLog

class AuditContext:
    def __init__(self):
        self.pending_creates = []
        self.pending_deletes = []
    
    def add_create(self, instance):
        self.pending_creates.append(instance)
    
    def add_delete(self, instance):
        self.pending_deletes.append(instance)

        