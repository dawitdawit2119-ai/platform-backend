from __future__ import annotations
from enum import Enum

class OrganizationTypeEnum(Enum):
    SHIPPER = "shipper"
    TRANSPORTER = "transporter"
    BACKOFFICE = "backoffice"
    CLEARING_AGENT = "clearing_agent"  # customs clearing agent / broker company



