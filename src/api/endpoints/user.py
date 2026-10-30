

from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from src.core.api_utils import build_filters
from src.core.security.password import hash_password
from src.core.security.dependencies import admin_or_cs #FIXME

from src.api.schemas.user import UserPaginatedResponse, UserProfileBase, UserRegisterBase, UserRegisterResponse
from src.domain.enums.user import UserStatusEnum, UserTypeEnum
from src.domain.enums.organization import OrganizationTypeEnum
from src.core.exceptions import CustomHTTPException
from src.email.service import EmailTemplateService
from src.models.models import BackOffice, ShipperUser, TransporterUser, User
from src.repositories.dependencies import get_repository, get_user_aware_repository
from src.repositories.organization_repository import OrganizationRepository
from src.repositories.user_repository import UserRepository
from src.repositories.backoffice_repository import BackOfficeUserRepository
from src.repositories.shipper_repository import ShipperUserRepository
from src.repositories.transporter_repository import TransporterUserRepository

router = APIRouter(dependencies=[Depends(admin_or_cs)])

ORG_REQUIRED_USER_TYPES = [UserTypeEnum.SHIPPER, UserTypeEnum.TRANSPORTER, UserTypeEnum.CLEARING_AGENT]


get_user_repo = get_user_aware_repository(repo_cls=UserRepository)
get_organization_repo = get_user_aware_repository(repo_cls=OrganizationRepository)

get_backoffice_user_repo = get_user_aware_repository(repo_cls=BackOfficeUserRepository)
get_shipper_user_repo = get_user_aware_repository(repo_cls=ShipperUserRepository)
get_transporter_user_repo = get_user_aware_repository(repo_cls=TransporterUserRepository)

@router.post("/register", response_model=UserRegisterResponse, status_code=status.HTTP_201_CREATED)
def register_user(
    req: UserRegisterBase,
    repo: UserRepository = Depends(get_user_repo),
    repo_org: OrganizationRepository = Depends(get_organization_repo),
    backoffice_user_repo: OrganizationRepository = Depends(get_backoffice_user_repo),
    shipper_user_repo: ShipperUserRepository = Depends(get_shipper_user_repo),
    transporter_user_repo: TransporterUserRepository = Depends(get_transporter_user_repo)
    ):
    
    
    if repo.exists(filters={User.username: req.username, User.email: req.email}):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already registered"
        )
    if(req.user_type in ORG_REQUIRED_USER_TYPES and req.organization_id == None):
        raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Organization data missed"
            )

    org = repo_org.get(id=req.organization_id) if req.organization_id != None else None
    if req.organization_id != None and not org:
        raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Organization not found"
            )

    # Clearing agent users must belong to a clearing agent organization, and only to one
    if org is not None:
        is_agent_org = org.type == OrganizationTypeEnum.CLEARING_AGENT
        if (req.user_type == UserTypeEnum.CLEARING_AGENT) != is_agent_org:
            raise CustomHTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Clearing agent users must be linked to a clearing agent organization "
                "(and clearing agent organizations can only have clearing agent users)",
                code="ORGANIZATION_TYPE_MISMATCH",
            )

    # Create base User
    # new_user = User(
    #     username=req.username,
    #     password=hash_password(req.password),
    #     email=req.email,
    #     phone=req.phone,
    #     first_name=req.first_name,
    #     last_name=req.last_name,
    #     user_type=req.user_type,
    #     organization_id=req.organization_id,
    #     status=UserStatusEnum.ACTIVE
    # )

    temporary_password: str = req.password
    req.password = hash_password(req.password)

    new_user: User = repo.create(req.model_dump())
    
    if org:
        new_user.organization = org
        repo.commit()

    # Create the appropriate profile based on user_type
    if req.user_type == UserTypeEnum.TRANSPORTER:
        profile = UserProfileBase(user_id=new_user.id)
        transporter_user_repo.create(profile.model_dump())
    elif req.user_type == UserTypeEnum.SHIPPER:
        profile = UserProfileBase(user_id=new_user.id)
        shipper_user_repo.create(profile.model_dump())
    elif req.user_type == UserTypeEnum.CLEARING_AGENT:
        # No profile table: a clearing agent is identified by user_type + its clearing agent organization
        pass
    else:
        profile = UserProfileBase(user_id=new_user.id)
        backoffice_user_repo.create(profile.model_dump())

    EmailTemplateService.send_user_created(to_email=new_user.email, 
                                           user_name=new_user.username, temporary_password=temporary_password)
    return new_user



@router.get("/", response_model=UserPaginatedResponse)
def list_users(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    email: Optional[str] = None,
    user_type: Optional[UserTypeEnum] = None,
    status: Optional[UserStatusEnum] = None,
    organization_id: Optional[int] = None,
    repo: UserRepository = Depends(get_user_repo)
):
    filters = build_filters(
        status=status.name if status else status,
        email=email,
        user_type=user_type.name if user_type else user_type,
        organization_id=organization_id)
    
    items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)

    return UserPaginatedResponse(
        status=True,
        message="User fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )