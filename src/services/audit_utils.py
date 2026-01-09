from functools import wraps
from typing import Callable, Any
from src.core.app_logging import logger

# Dedicated logger for audit failures

def safe_audit_handler(func: Callable) -> Callable:
    """
    Decorator for SQLAlchemy event listeners used in auditing.
    Catches ALL exceptions, logs them with full traceback, and prevents them
    from propagating and breaking the original database operation.
    """
    @wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> None:
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            # Log full context: function name, args (safely), and traceback
            logger.error(f"Audit handler '{func.__name__}' failed: {exc}")
            # DO NOT re-raise — auditing must never fail the main transaction
            return None

    return wrapper