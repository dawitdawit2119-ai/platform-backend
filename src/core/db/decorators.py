from functools import wraps
from typing import Callable, Any
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from src.core.exception.database_exceptions import map_sqlalchemy_exception

def transactional(readonly: bool = False):
    """
    Simple transactional decorator that works with BaseRepository.
    
    - For readonly=True: Just runs the function without transaction management
    - For readonly=False: Wraps the function in a transaction with automatic commit/rollback
    
    Usage:
        @transactional()
        def create_with_log(self, data):
            # This runs in a transaction
            item = self.create(data)
            return item
            
        @transactional(readonly=True)
        def get_with_details(self, id):
            # This doesn't manage transactions
            return self.get(id)
    """
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(self, *args, **kwargs) -> Any:
            # Get the database session
            db: Session = self.db
            
            # Check if already in transaction
            already_in_transaction = db.in_transaction()
            
            # If readonly, just execute the function
            if readonly:
                return func(self, *args, **kwargs)
            
            # Ensure methods know they are inside a transaction
            # kwargs['transactional'] = True

            # Set a temporary flag on self
            old_flag = getattr(self, "_in_transaction", False)
            self._in_transaction = True

            try:
                if already_in_transaction:
                    # Nested transaction
                    with db.begin_nested():
                        return func(self, *args, **kwargs)
                else:
                    with db.begin():
                        return func(self, *args, **kwargs)
            except Exception as e:
                if isinstance(e, SQLAlchemyError):
                    raise map_sqlalchemy_exception(e, model=getattr(self, 'model', None))
                raise
            finally:
                # Restore previous state
                self._in_transaction = old_flag

            """
            # If already in a transaction, use savepoint for nested transaction
            if already_in_transaction:
                with db.begin_nested():
                    try:
                        result = func(self, *args, **kwargs)
                        # Let outer transaction handle commit
                        return result
                    except Exception as e:
                        # The savepoint will rollback automatically
                        # Map SQLAlchemy exceptions
                        if isinstance(e, SQLAlchemyError):
                            raise map_sqlalchemy_exception(e, model=getattr(self, 'model', None))
                        raise
            else:
                # Start new transaction
                with db.begin():
                    try:
                        result = func(self, *args, **kwargs)
                        # Auto-commit when block exits successfully
                        return result
                    except Exception as e:
                        # Transaction will rollback automatically
                        if isinstance(e, SQLAlchemyError):
                            raise map_sqlalchemy_exception(e, model=getattr(self, 'model', None))
                        raise
            """
        
        return wrapper
    return decorator


def transactional_endpoint():
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            # Collect all repositories
            repos = []
            for arg in list(args) + list(kwargs.values()):
                if hasattr(arg, "db"):
                    repos.append(arg)

            if not repos:
                raise RuntimeError("transactional_endpoint requires at least one repository")

            # Ensure all repos share the same session
            db: Session = repos[0].db
            for r in repos:
                if r.db is not db:
                    raise RuntimeError("All repositories must share the same DB session")

            # Enable transactional flag
            old_flags = {r: getattr(r, "_in_transaction", False) for r in repos}
            for r in repos:
                r._in_transaction = True
            
            already_in_transaction = db.in_transaction()

            try:
                if already_in_transaction:
                    # Nested transaction
                    with db.begin_nested():
                        return func(*args, **kwargs)
                else:
                    with db.begin():
                        return func(*args, **kwargs)
            except SQLAlchemyError as e:
                raise map_sqlalchemy_exception(e)
            finally:
                for r, old in old_flags.items():
                    r._in_transaction = old

        return wrapper
    return decorator