"""Password reset codes: generated with `secrets`, stored only as a peppered HMAC bound to the user."""
import hashlib
import hmac
import secrets

from src.core.settings.auth_settings import auth_settings


def generate_reset_code() -> str:
    length = min(max(int(auth_settings.reset_code_length), 6), 10)
    return f"{secrets.randbelow(10 ** length):0{length}d}"


def hash_reset_code(user_id: int, code: str) -> str:
    message = f"{user_id}:{code.strip()}".encode()
    return hmac.new(auth_settings.effective_reset_code_pepper.encode(), message, hashlib.sha256).hexdigest()


def verify_reset_code(user_id: int, code: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_reset_code(user_id, code), stored_hash or "")
