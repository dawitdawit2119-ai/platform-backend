from fastapi import Depends
from sqlalchemy.orm import Session
from src.core.db.session import get_db
from src.models.models import User, BackOffice
from src.core.security.password import hash_password
from src.domain.enums.user import UserStatusEnum, UserTypeEnum
from src.core.settings.first_run_settings import first_run_Settings


## REGISTER ADMIN CS USER
def register_admin(db: Session):

    if not first_run_Settings.bootstrap_admin:
        return
    
    # 1. Check if exists using pure SQLAlchemy
    existing_user = db.query(User).filter(
        (User.email == first_run_Settings.admin_email) | (User.username == first_run_Settings.admin_user_name)
    ).first()

    if existing_user:
        return existing_user

    # 2. Create User Instance
    new_user = User(
        username=first_run_Settings.admin_user_name,
        email=first_run_Settings.admin_email,
        password=hash_password(first_run_Settings.admin_password),
        first_name=first_run_Settings.admin_first_name,
        last_name=first_run_Settings.admin_last_name,
        phone=first_run_Settings.admin_phone,
        user_type=UserTypeEnum.CUSTOMER_SUPPORT,
        status=UserStatusEnum.ACTIVE
    )

    db.add(new_user)
    db.flush()  # flush to get the new_user.id without committing yet

    # 3. Create BackOffice Profile
    new_profile = BackOffice(
        user_id=new_user.id
        # add other required backoffice fields here
    )

    db.add(new_profile)
    db.flush()
    db.commit()
    db.refresh(new_user)

    return new_user
