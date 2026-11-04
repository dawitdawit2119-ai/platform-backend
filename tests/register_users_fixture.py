from typing import List, Optional
from src.core.db.session import SessionLocal
from src.core.security.password import hash_password
from src.domain.enums.user import UserStatusEnum, UserTypeEnum
from src.models.models import Organization, User
from src.domain.enums.organization import OrganizationTypeEnum
from typing import Dict, Optional


# Login requires at least 8 characters.
TEST_PASSWORD = "Pass1234!"

RAW_USER_DATA = [
    {"username": "admin", "email":"test_admin@mail.com","password": TEST_PASSWORD, "user_type": UserTypeEnum.ADMIN,
        "first_name": "Admin", "last_name": "User", "phone": "+251922466298", "status": UserStatusEnum.ACTIVE},
    {"username": "shipper1", "email":"test_shipper1@mail.com", "password": TEST_PASSWORD, "user_type": UserTypeEnum.SHIPPER, 
        "first_name": "Shipperone", "last_name": "User", "phone": "+251922466298", "status": UserStatusEnum.ACTIVE},
    {"username": "shipper2", "email":"test_shipper2@mail.com", "password": TEST_PASSWORD, "user_type": UserTypeEnum.SHIPPER, 
        "first_name": "Shippertwo", "last_name": "User", "phone": "+251922466298", "status": UserStatusEnum.ACTIVE},
    {"username": "transporter1", "email":"test_transporter1@mail.com", "password": TEST_PASSWORD, "user_type": UserTypeEnum.TRANSPORTER, 
        "first_name": "Transporterone", "last_name": "User", "phone": "+251922466298", "status": UserStatusEnum.ACTIVE},
    {"username": "transporter2", "email":"test_transporter2@mail.com", "password": TEST_PASSWORD, "user_type": UserTypeEnum.TRANSPORTER, 
        "first_name": "Transportertwo", "last_name": "User", "phone": "+251922466298", "status": UserStatusEnum.ACTIVE},
    {"username": "cs1", "email":"test_cs1@mail.com", "password": TEST_PASSWORD, "user_type": UserTypeEnum.CUSTOMER_SUPPORT,
        "first_name": "Csone", "last_name": "User", "phone": "+251922466298", "status": UserStatusEnum.ACTIVE},
]

RAW_ORGANIZATION_DATA = [
    {"name": "Global Logistics Corp", "email": "test_contact@globallogistics.com", "phone": "0911000001", "type": OrganizationTypeEnum.SHIPPER},
    {"name": "Apex Manufacturing", "email": "test_shipping@apex.com", "phone": "0911000002", "type": OrganizationTypeEnum.SHIPPER},
    {"name": "Swift Transporters Ltd", "email": "test_info@swifttrans.com", "phone": "0922000002", "type": OrganizationTypeEnum.TRANSPORTER},
    {"name": "Blue Nile Trucking", "email": "test_ops@bluenile.com", "phone": "0922000003", "type": OrganizationTypeEnum.TRANSPORTER},
]

class UserOrgDataFactory:
    """Factory to provide test users and organizations for tests."""

    @classmethod
    def get_org_by_type(cls, org_type: OrganizationTypeEnum, index: int = 0) -> Optional[Organization]:
        # 1. Filter the list
        matches = [org for org in RAW_ORGANIZATION_DATA if org["type"] == org_type]
        
        # 2. Return the specific match if it exists
        if 0 <= index < len(matches):
            res = matches[index]
            return Organization(name = res["name"], email = res["email"], phone = res["phone"], type = res["type"])
        
        return None
    
    @classmethod
    def get_user_credentials_by_type(cls, user_type: UserTypeEnum, index: int = 0) -> Optional[Dict[str, str]]:
        # 1. Filter the list for the specific type
        matches = [u for u in RAW_USER_DATA if u["user_type"] == user_type]
        
        # 2. Check if the index exists within the matches
        if 0 <= index < len(matches):
            selected = matches[index]
            return {
                # "username": selected["username"],
                "email": selected["email"],
                "password": selected["password"],
                "role": selected["user_type"].value,
                "captcha_id": "test-id-123",
                "captcha_solution": "ABCDEF"
            }
            
        return None

    @classmethod
    def get_user_login_detail_by_type(cls, user_type: UserTypeEnum, index: int = 0) -> Optional[Dict[str, str]]:
        """
        Returns (email, username, password, user_type_value) for the selected user.
        """
        # 1. Filter the list
        # Note: Using u.get("type") to match your RAW_USER_DATA key
        matches = [u for u in RAW_USER_DATA if u.get("type") == user_type]
        
        # 2. Check index and return tuple
        if 0 <= index < len(matches):
            selected = matches[index]
            return ( selected["email"], selected["username"], selected["password"], selected["type"].value )
            
        return None

    @classmethod
    def get_user_by_type(cls, user_type: UserTypeEnum, index: int = 0) -> Optional[User]:

        # 1. Filter the list for the specific type
        matches = [u for u in RAW_USER_DATA if u["user_type"] == user_type]
        
        # 2. Check if the index exists within the matches
        if 0 <= index < len(matches):
            selected = matches[index]
            return User(
                username=selected["username"],
                email=selected["email"],
                password=selected["password"],
                first_name=selected["first_name"],
                last_name=selected["last_name"],
                phone=selected["phone"],
                user_type=selected["user_type"],
                status=selected["status"]
            )
            
        return None

    @classmethod
    def register_organization(cls, data: Organization):
        with SessionLocal() as db:
                db.add(data)
                db.commit()
                db.refresh(data)
                return data

    @classmethod
    def register_user(cls, data: User) -> User:
        with SessionLocal() as db:
                data.password = hash_password(data.password)
                db.add(data)
                db.commit()
                db.refresh(data)
                return data
