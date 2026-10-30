from enum import Enum


class UserTypeEnum(Enum):
    TRANSPORTER = "transporter"
    SHIPPER = "shipper"
    ADMIN = "admin" #FIXME
    CUSTOMER_SUPPORT = "cs"
    BACKOFFICE = "backoffice"
    CLEARING_AGENT = "clearing_agent"  # customs broker user; belongs to a clearing_agent organization


class UserStatusEnum(Enum):
    ACTIVE = "active"
    IN_ACTIVE = "in_active"


