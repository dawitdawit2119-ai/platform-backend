import uuid
from datetime import datetime

def generate_tracking_number() -> str:
    return f"SHP-{datetime.utcnow().strftime('%Y%m%d')}-{uuid.uuid4().hex[:12].upper()}"
