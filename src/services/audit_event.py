from sqlalchemy import event
from sqlalchemy.orm import Session
from src.services.audit_manager import AuditManager
from src.services.audit_utils import safe_audit_handler

def register_audit_listeners():
    @event.listens_for(Session, "before_flush")
    @safe_audit_handler
    def before_flush(session, *_):
        # Lazy import inside function to break circular import
        from src.models.models import AuditLog

        for obj in session.deleted:
            if not isinstance(obj, AuditLog):
                AuditManager.create_audit_entry(
                    session, obj, "DELETE",
                    old_data=AuditManager.get_safe_row_data(obj)
                )

        for obj in session.dirty:
            if session.is_modified(obj) and not isinstance(obj, AuditLog):
                changes, old, new = AuditManager.get_changes(instance=obj, session=session)
                if changes:
                    AuditManager.create_audit_entry(
                        session, obj, "UPDATE",
                        old_data=old,
                        new_data=new,
                        changes=changes
                    )

    @event.listens_for(Session, "after_flush")
    @safe_audit_handler
    def after_flush(session, *_):
        from src.models.models import AuditLog  # Lazy import here too
        for obj in session.new:
            if not isinstance(obj, AuditLog):
                AuditManager.create_audit_entry(
                    session, obj, "CREATE",
                    new_data=AuditManager.get_safe_row_data(obj)
                )

    @event.listens_for(Session, "after_bulk_delete")
    @safe_audit_handler
    def after_bulk_delete(delete_context):
        """Handle bulk delete operations"""
        pass

    @event.listens_for(Session, "after_bulk_update")
    @safe_audit_handler
    def after_bulk_update(update_context):
        """Handle bulk update operations"""
        pass
