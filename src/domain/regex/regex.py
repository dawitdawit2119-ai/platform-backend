import re
from pydantic import BaseModel, Field, field_validator

PASSWORD_REGEX = re.compile(
    r"""
    ^(?=.*[a-z])        # at least one lowercase
     (?=.*[A-Z])        # at least one uppercase
     (?=.*\d)           # at least one digit
     (?=.*[@$!%*?&#])   # at least one special char
     [A-Za-z\d@$!%*?&#]
     {8,}$              # minimum length 8
    """,
    re.VERBOSE,
)


USERNAME_REGEX = re.compile(
    r"^[a-z][a-z0-9._]{2,29}$"
)

RESERVED_USERNAMES = {
    "admin",
    "root",
    "system",
    "support",
    "superuser",
}

E164_PHONE_REGEX = re.compile(r"^\+[1-9]\d{7,14}$")