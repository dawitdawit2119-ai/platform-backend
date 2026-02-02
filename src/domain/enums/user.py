from enum import Enum


class UserTypeEnum(Enum):
    TRANSPORTER = "transporter"
    SHIPPER = "shipper"
    ADMIN = "admin" #FIXME
    CUSTOMER_SUPPORT = "cs"
    BACKOFFICE = "backoffice"


class UserStatusEnum(Enum):
    ACTIVE = "active"
    IN_ACTIVE = "in_active"


