from fastapi import APIRouter, Depends, Query, status
from typing import Optional
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from src.domain.enums.container import ContainerSizeEnum
from src.domain.enums.truck import TruckAxleTypeEnum, TruckTypeEnum
from src.repositories.dependencies import get_tenant_aware_repository
from src.repositories.price_quote_repository import PriceQuoteRepository
from src.repositories.document_repository import DocumentRepository
from src.core.security.dependencies import get_current_user, transporter_only
from src.core.exceptions import CustomHTTPException
from src.api.schemas.price_quote import (
    PriceQuoteCreate, PriceQuoteUpdate, PriceQuoteResponse, PriceQuotePaginatedResponse
)
from src.api.schemas.generic import GenericCUDResponse
from src.core.api_utils import build_filters
from src.domain.enums.price_quote import PriceQuoteStatusEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.document import DocumentTypeEnum,DocumentStatusEnum

router = APIRouter(dependencies=[Depends(transporter_only)])
get_quote_repo = get_tenant_aware_repository(PriceQuoteRepository)
get_document_repo = get_tenant_aware_repository(DocumentRepository)


@router.get("/", response_model=PriceQuotePaginatedResponse)
def list_quotes(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),

    origin: Optional[LocationEnum] = None,
    destination: Optional[LocationEnum] = None,
    status: Optional[PriceQuoteStatusEnum] = None,
    truck_type: Optional[TruckTypeEnum] = None,
    container_size: Optional[ContainerSizeEnum] = None,
    axle_type: Optional[TruckAxleTypeEnum] = None,
    repo: PriceQuoteRepository = Depends(get_quote_repo),
):
    filters = build_filters(
        origin=origin.name if origin else None,
        destination=destination.name if destination else None,
        status=status.value if status else None,
        truck_type=truck_type.value if truck_type else None,
        container_size=container_size.value if container_size else None,
        axle_type=axle_type.value if axle_type else None,
    )

    items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)

    return PriceQuotePaginatedResponse(
        status=True,
        message="Price quotes fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )

@router.get("/{id}", response_model=PriceQuoteResponse)
def get_quote(
    id: int,
    repo: PriceQuoteRepository = Depends(get_quote_repo)
):
    """
    Get a single price quote by ID.
    """
    quote = repo.get(id)
    if not quote:
        raise CustomHTTPException(
            status.HTTP_404_NOT_FOUND,
            "Price quote not found",
            code="QUOTE_NOT_FOUND"
        )
    return PriceQuoteResponse.model_validate(quote)


@router.post("/", status_code=status.HTTP_201_CREATED)
def create_quote(
    payload: PriceQuoteCreate,
    repo: PriceQuoteRepository = Depends(get_quote_repo),
    current_user_payload: dict = Depends(get_current_user),
    document_repo: DocumentRepository = Depends(get_document_repo),
):
    org_id = current_user_payload.get("organization_id")
    # Validate that all required documents exist before creating price quotes.
    # If validation fails, quotes are not created and the transporter will not
    # appear in the recommendation list, as recommendations are based on quotes.

    required_docs = [
    DocumentTypeEnum.TRADE_LICENCE
    ]

    is_valid = document_repo.has_required_documents(
     organization_id=org_id,
     document_types=required_docs,
     allowed_statuses=[DocumentStatusEnum.APPROVED],
    )

    if not is_valid:
     raise CustomHTTPException(
        status.HTTP_400_BAD_REQUEST,
        "The required Trade License document is missing or has not been approved",
        code="MISSING_DOCUMENTS",
     )

    # ---- BUSINESS RULES  ----
    if payload.amount <= 0:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Quote value must be greater than 0", code="QUOTE_INVALID_PRICE")
    if payload.origin == payload.destination:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Destination cannot be the same as origin", code="QUOTE_INVALID_ROUTE")
    if payload.gross_weight_max < payload.gross_weight_min:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "gross_weight_max must be >= gross_weight_min", code="QUOTE_INVALID_WEIGHT")

    # ---- ROBUSTNESS RULE (DEDUPLICATION using user org_id) ----
    if repo.similar_quote_exists(payload, org_id):
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "A similar quote already exists and is either ACTIVE or still DRAFT",
            code="QUOTE_DUPLICATE_EXISTS"
        )

    # ---- CREATE IF NO SIMILAR FOUND ----
    quote = repo.create(payload.model_dump())

    return GenericCUDResponse(
        status=True,
        success_message="Quote created successfully",
        result=PriceQuoteResponse.model_validate(quote)
    )

@router.patch("/{id}")
def update_quote(
    id: int,
    req: PriceQuoteUpdate,
    repo: PriceQuoteRepository = Depends(get_quote_repo)
):
    # Fetch the quote
    quote = repo.get(id)

    # Prevent updates if quote is already active and before 7 dayes of activation
    if quote.status == PriceQuoteStatusEnum.ACTIVE and quote.valid_from:
       now = datetime.now(timezone.utc)

       if now < quote.valid_from + timedelta(days=7):
          raise CustomHTTPException(
             status.HTTP_400_BAD_REQUEST,
             "Active quote cannot be updated before 7 days",
             code="QUOTE_ACTIVE_LOCKED"
         )


    # Extract only the fields sent by the client
    update_data = req.model_dump(exclude_unset=True)

    # ----- ADD ROBUSTNESS / DEDUPLICATION CHECK -----
    merged_payload = deepcopy(req)
    # Fill missing fields with current quote values
    for field in ["origin", "destination", "container_size", "truck_type", "axle_type", "gross_weight_min", "gross_weight_max", "amount"]:
        if getattr(merged_payload, field, None) is None:
            setattr(merged_payload, field, getattr(quote, field))

    # Call similar_quote_exists excluding current quote id
    if repo.similar_quote_exists(merged_payload, quote.organization_id, exclude_id=quote.id):
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "A similar quote already exists and is either ACTIVE or still DRAFT",
            code="QUOTE_DUPLICATE_EXISTS"
        )
    # ----------------------------------------------

    # Amount validation
    amount = update_data.get("amount", quote.amount)
    if amount is not None and amount <= 0:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Quote value must be greater than 0",
            code="QUOTE_INVALID_PRICE"
        )

    # Route validation
    origin = update_data.get("origin", quote.origin)
    destination = update_data.get("destination", quote.destination)
    if origin and destination and origin == destination:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Destination cannot be the same as origin",
            code="QUOTE_INVALID_ROUTE"
        )

    # Gross weight validation
    gross_min = update_data.get("gross_weight_min", quote.gross_weight_min)
    gross_max = update_data.get("gross_weight_max", quote.gross_weight_max)
    if gross_max is not None and gross_min is not None and gross_max < gross_min:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "gross_weight_max must be >= gross_weight_min",
            code="QUOTE_INVALID_WEIGHT"
        )

    # --- AUTOMATIC valid_from / valid_to WHEN STATUS CHANGES TO ACTIVE ---
    if update_data.get("status") == PriceQuoteStatusEnum.ACTIVE:
        now = datetime.now(timezone.utc)
        update_data["valid_from"] = now
        update_data["valid_to"] = now + timedelta(days=14)

    # Update the quote in the database
    updated_quote = repo.update(id, update_data)

    # Return response
    return GenericCUDResponse(
        status=True,
        success_message="Quote updated successfully",
        result=PriceQuoteResponse.model_validate(updated_quote)
    )



@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_quote(id: int, repo: PriceQuoteRepository = Depends(get_quote_repo)):
    quote = repo.get(id)

    if quote.status == PriceQuoteStatusEnum.ACTIVE:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Cannot delete an active quote", code="QUOTE_ACTIVE")
    repo.soft_delete(id)
    return
