from datetime import date, datetime
import json
from typing import Optional, Dict, Any, List, Tuple
from sqlalchemy.orm import declarative_base, sessionmaker, Session, attributes
from sqlalchemy import (
    UUID,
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
from datetime import datetime, date, time, timedelta
from decimal import Decimal
from uuid import UUID
from enum import Enum
import base64
from src.core.db.session import Base
from sqlalchemy.orm.collections import InstrumentedList

# Never copy secrets into audit_log
REDACTED = "***"
SENSITIVE_FIELDS = {"password", "solution", "token", "jti", "replaced_by", "code_hash"}
SENSITIVE_FIELDS_BY_TABLE = {
    "otp": {"code"},
    "gps_client_state": {"token"},
    "payout_account": {"account_number", "phone"},
    "payout": {"destination"},
}


def _redact(table_name: str, data: Optional[Dict]) -> Optional[Dict]:
    if not data:
        return data
    fields = SENSITIVE_FIELDS | SENSITIVE_FIELDS_BY_TABLE.get(table_name, set())
    return {
        k: ((REDACTED, REDACTED) if isinstance(v, (tuple, list)) and len(v) == 2 else REDACTED)
        if k in fields and v is not None else v
        for k, v in data.items()
    }


class AuditManager:
    """Centralized audit logging manager"""
    
    @staticmethod
    def create(session: Session, instance, action: str, **kwargs):
        """Main entry point called by event listeners"""
        return AuditManager.create_audit_entry(
            session=session,
            instance=instance,
            action=action,
            **kwargs
        )
    
    @staticmethod
    def is_sqlalchemy_model(value):
        try:
            # This checks if the object is actually known to the ORM
            return inspect(value).mapper is not None
        except Exception:
            return False
    
    @staticmethod
    def get_changes(instance, session: Session) -> Tuple[Dict, Dict, Dict]:
        """Extract changes between original and current state"""
        changes = {}
        old_state = {}
        new_state = {}
        
        state = attributes.instance_state(instance)
        inspected = inspect(instance)
        
        for attr in state.attrs:
            history = attr.history
            
            if(type(attr.value) in [InstrumentedList] or
               issubclass(type(attr.value), Base) or
               AuditManager.is_sqlalchemy_model(attr.value)):
               
                continue

            if history.has_changes():
                old_val = AuditManager.json_serializable(history.deleted[0]) if history.deleted else None
                new_val = AuditManager.json_serializable(history.added[0]) if history.added else None
                changes[attr.key] = (old_val, new_val)
                old_state[attr.key] = old_val
                new_state[attr.key] = new_val
            else:
                # For unchanged fields, get current value
                current_val = AuditManager.json_serializable(getattr(instance, attr.key, None))
                old_state[attr.key] = current_val
                new_state[attr.key] = current_val
        
        return changes, old_state, new_state
    
    @staticmethod
    def get_row_data(instance) -> Dict[str, Any]:
        """Extract all column values as dict"""
        data = {}
        for col in instance.__table__.columns:
            val = getattr(instance, col.key, None)
            data[col.key] = val
        return data
    
    @staticmethod
    def json_serializable(value):
        """
        Convert common non-JSON-serializable objects to JSON-safe equivalents.
        Suitable for use as the 'default' handler in json.dumps().
        
        Handles:
        - datetime, date, time → ISO 8601 strings
        - timedelta → total seconds (float)
        - UUID → string
        - Decimal → string (preserves precision)
        - bytes → base64-encoded string
        - Enum → enum value (usually str or int)
        - set/frozenset → sorted list (deterministic)
        - Any object with .isoformat() or .__str__() fallback
        """
        if value is None:
            return None
        
        if isinstance(value, (datetime, date, time)):
            if hasattr(value, "isoformat"):
                return value.isoformat()
            return str(value)  # fallback (rare)

        if isinstance(value, timedelta):
            return value.total_seconds()  # e.g., 3600.0 for 1 hour

        if isinstance(value, UUID):
            return str(value)

        if isinstance(value, Decimal):
            return str(value)  # safest way to preserve precision

        if isinstance(value, bytes):
            try:
                # Try UTF-8 decoding first (common for text data)
                return "Byte" #value.decode('utf-8')
            except UnicodeDecodeError:
                # Fallback to base64 for binary data (e.g., uploaded files, hashes)
                return "Byte" #base64.b64encode(value).decode('ascii')

        if isinstance(value, Enum):
            return value.value  # Most enums store meaningful values

        if isinstance(value, (set, frozenset)):
            return sorted(list(value))  # Sets are not ordered; sort for consistency

        if isinstance(value, (list, tuple, set, frozenset)):
            # Recursively serialize nested structures
            return [AuditManager.json_serializable(v) for v in value]

        if isinstance(value, dict):
            return {
                AuditManager.json_serializable(k): AuditManager.json_serializable(v)
                for k, v in value.items()
            }

        # Fallback for custom objects: try common methods
        if hasattr(value, "__dict__"):
            # Convert simple objects to dict (be careful with large/circular objects)
            return AuditManager.json_serializable(value.__dict__)

        if hasattr(value, "isoformat"):
            return value.isoformat()

        if hasattr(value, "__str__"):
            return str(value)

        raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")

    
    @staticmethod
    def get_safe_row_data(instance) -> Dict[str, Any]:
        """Extract row data with JSON-safe values"""
        data = {}
        for col in instance.__table__.columns:
            val = getattr(instance, col.key, None)
            if val is not None:
                try:
                    # Test if it's already serializable
                    # json.dumps(val, default=AuditManager.json_serializable)
                    data[col.key] = AuditManager.json_serializable(val)
                except TypeError:
                    # Fallback: convert using our handler
                    data[col.key] = "INVALID"
            else:
                data[col.key] = None
        return data
    
    @staticmethod
    def get_safe_changes(instance, session: Session) -> Tuple[Dict, Dict, Dict]:
        """Get changes with JSON-safe values"""
        changes = {}
        old_state = {}
        new_state = {}

        state = attributes.instance_state(instance)
        for attr in state.attrs:
            history = attr.history
            if history.has_changes():
                old_val = history.deleted[0] if history.deleted else None
                new_val = history.added[0] if history.added else None

                # Convert both old and new to safe values
                old_safe = AuditManager._safe_value(old_val)
                new_safe = AuditManager._safe_value(new_val)

                changes[attr.key] = (old_safe, new_safe)
                old_state[attr.key] = old_safe
                new_state[attr.key] = new_safe
            else:
                current_val = getattr(instance, attr.key, None)
                old_state[attr.key] = AuditManager._safe_value(current_val)
                new_state[attr.key] = AuditManager._safe_value(current_val)

        return changes, old_state, new_state

    @staticmethod
    def _safe_value(val):
        """Internal helper to safely convert a single value"""
        if val is None:
            return None
        try:
            json.dumps(val, default=AuditManager.json_serializable)
            return val
        except TypeError:
            return AuditManager.json_serializable(val)
    
        
    @staticmethod
    def create_audit_entry(
        session: Session,
        instance,
        action: str,
        old_data: Optional[Dict] = None,
        new_data: Optional[Dict] = None,
        changes: Optional[Dict] = None,
    ):
        """Create audit log entry"""
        # LAZY import to break circular dependency
        from src.models.models import AuditLog
        current_user_id = session.info.get("current_user_id")
        organization_id = session.info.get("organization_id")
        # Get the record ID - handle both before and after flush
        record_id = None
        if action == "CREATE" and not hasattr(instance, 'id'):
            # For CREATE, we'll get the ID after flush
            record_id = 0
        else:
            record_id = getattr(instance, 'id', None)
        
        table_name = instance.__tablename__
        audit = AuditLog(
            user_id=current_user_id if current_user_id else None,
            table_name=table_name,
            record_id=record_id,
            action=action,
            old_data=_redact(table_name, old_data),
            new_data=_redact(table_name, new_data),
            changes=_redact(table_name, changes),
            organization_id=organization_id
        )
        session.add(audit)
        return audit
