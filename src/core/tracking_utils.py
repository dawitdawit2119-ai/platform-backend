import uuid
import re

# Regex pattern for 32-character uppercase hex UUID
TRACKING_NUMBER_REGEX = re.compile(r"^[A-F0-9]{32}$")

def generate_tracking_number() -> str:
    # Generate a full UUID v4 and convert to 32-character uppercase hex string
    return uuid.uuid4().hex.upper()

def is_valid_tracking_number(tracking_number: str) -> bool:
    """
    Standalone method to check if tracking number is valid.
    Returns True if valid, False if invalid.
    """
    return bool(TRACKING_NUMBER_REGEX.fullmatch(tracking_number))
