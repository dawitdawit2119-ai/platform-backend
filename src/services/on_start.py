from fastapi import Depends
from sqlalchemy.orm import Session
from src.core.db.session import get_db
from src.models.models import User, BackOffice
from src.core.security.password import hash_password
from src.domain.enums.user import UserStatusEnum, UserTypeEnum


def register_admin(db: Session):
    # 1. Check if exists using pure SQLAlchemy
    existing_user = db.query(User).filter(
        (User.email == "admin@mail.com") | (User.username == "admin")
    ).first()

    if existing_user:
        return existing_user

    # 2. Create User Instance
    new_user = User(
        username="admin",
        email="admin@mail.com",
        password=hash_password("pass123"),
        first_name="Abebe Kebede",
        last_name="Name",
        phone="0922445566",
        user_type=UserTypeEnum.ADMIN,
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
