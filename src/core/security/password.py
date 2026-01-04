import hashlib
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

password_hash = PasswordHash((Argon2Hasher(),))
def hash_password(raw_password: str) -> str:
    return password_hash.hash(raw_password)


def verify_password(raw_password: str, hashed_password: str) -> bool:
    """
    Verify password against hash.
    Supports both old SHA256 hashes (for migration) and new argon2 hashes.
    """
    # 1. Check for legacy SHA256 format (64 hex characters)
    if len(hashed_password) == 64 and all(c in '0123456789abcdef' for c in hashed_password.lower()):
        # Use hashlib (built-in) for the legacy check
        computed_hash = hashlib.sha256(raw_password.encode()).hexdigest()
        return computed_hash == hashed_password.lower()
    
    # 2. Modern Argon2 verification using pwdlib
    try:
        return password_hash.verify(raw_password, hashed_password)
    except Exception:
        # If the hash is malformed or not recognized by Argon2Hasher
        return False