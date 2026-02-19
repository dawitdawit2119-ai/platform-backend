from typing import Any, Dict, List, Optional
from sqlalchemy import and_, select, func, or_, update
from sqlalchemy.orm import selectinload, joinedload
from src.api.schemas.price_quote import OrganizationPriceQoute, OrganizationPriceQuotesSchema, PriceQuoteResponse
from src.models.models import LocationLog, PriceQuote, Container, Organization,Truck
from datetime import datetime, timezone
from src.repositories.base_repository import BaseRepository
from src.domain.enums.price_quote import PriceQuoteStatusEnum
from src.domain.enums.truck import TruckStatusEnum

class PriceQuoteRepository(BaseRepository[PriceQuote]):
    model = PriceQuote

    def similar_quote_exists(self, payload, organization_id: int,exclude_id: Optional[int] = None) -> bool:
        """
        Returns True if a similar quote exists that is:
        - ACTIVE and not expired
        OR
        - still in DRAFT status
        Also ensures:
        - Optional axle_type filtering
        - Rejects overlapping gross weight ranges
        """
        now = datetime.now(timezone.utc)

        conditions = [
            PriceQuote.organization_id == organization_id,
            PriceQuote.origin == payload.origin,
            PriceQuote.destination == payload.destination,
            PriceQuote.container_size == payload.container_size,
            PriceQuote.truck_type == payload.truck_type,
            or_(
                and_(
                    PriceQuote.status == PriceQuoteStatusEnum.ACTIVE,
                    PriceQuote.valid_to >= now
                ),
                PriceQuote.status == PriceQuoteStatusEnum.DRAFT
            ),
            # Overlapping weight ranges
            payload.gross_weight_min <= PriceQuote.gross_weight_max,
            payload.gross_weight_max >= PriceQuote.gross_weight_min
        ]

        # Optional axle_type filter
        if getattr(payload, "axle_type", None):
            conditions.append(PriceQuote.axle_type == payload.axle_type)
        if exclude_id:
            conditions.append(PriceQuote.id != exclude_id)
        stmt = select(PriceQuote.id).where(and_(*conditions))

        existing = self.db.scalar(stmt)
        return bool(existing)


    def get_suggestions_for_shipment(
        self,
        shipment_id: int,
        page: int = 1,
        per_page: int = 10,
        sort: str = "containers_covered",
        order: str = "desc",
    ):
        """
        Returns shipment-level transporter suggestions.
        Steps:
        1. Filter containers for the shipment
        2. Pre-filtered container CTE to reduce join size
        3. Aggregate how many containers each organization can serve (distinct count)
        4. Join with Organization info
        5. Sort and paginate results
        6. Return items + total count
        """
        now = datetime.now(timezone.utc)
        offset = (page - 1) * per_page

        # Step 1: Fetch containers for this shipment
        containers_stmt = select(Container).where(Container.ship_id == shipment_id).options(selectinload(Container.ship))
        containers = self.db.scalars(containers_stmt).all()
        if not containers:
            return [], 0  # No containers, return empty


        # Step 2: Pre-filtered container CTE
        containers_cte = select(
            Container.id,
            Container.container_size,
            Container.gross_weight,
            Container.recommended_truck_type
        ).where(Container.ship_id == shipment_id).cte("containers_cte")

        # Step 3: Aggregate containers matched by organization
        subquery = (
            select(
                PriceQuote.organization_id.label("org_id"),
                func.count(func.distinct(containers_cte.c.id)).label("containers_covered")  # DISTINCT added
            )
            .join(
                containers_cte,
                (PriceQuote.container_size == containers_cte.c.container_size)
                & (PriceQuote.gross_weight_min <= containers_cte.c.gross_weight)
                & (PriceQuote.gross_weight_max >= containers_cte.c.gross_weight)
            )
            .where(
                PriceQuote.origin == containers[0].ship.origin,
                PriceQuote.destination == containers[0].ship.destination,
                PriceQuote.status == PriceQuoteStatusEnum.ACTIVE,
                PriceQuote.valid_to >= now,
                or_(
                    containers_cte.c.recommended_truck_type.is_(None),
                    containers_cte.c.recommended_truck_type == PriceQuote.truck_type
                )
            )
            .group_by(PriceQuote.organization_id)
        ).subquery()

        # Step 4: Join with Organization info
        query = (
            select(
                Organization.id,
                Organization.name,
                Organization.phone,
                Organization.email,
                subquery.c.containers_covered
            )
            .join(subquery, subquery.c.org_id == Organization.id)
        )

        # Step 5: Sorting
        reverse = order.lower() == "desc"
        sort_column = subquery.c.containers_covered if sort == "containers_covered" else Organization.name
        query = query.order_by(sort_column.desc() if reverse else sort_column.asc())

        # Step 6: Pagination
        query = query.offset(offset).limit(per_page)

        items = self.db.execute(query).all()

        # Step 7: Total count for paginated response
        count_query = select(func.count()).select_from(subquery)
        total = self.db.scalar(count_query) or 0

        return items, total







    def find_price_quotes_grouped_by_organization(
        self,
        origin: str,
        destination: str,
        gross_weights: List[float],
        container_size: str,
        truck_type: Optional[str] = None,
        axle_type: Optional[str] = None,
        include_draft: bool = False,
    ) -> List[OrganizationPriceQuotesSchema]:
        """
        Returns price quotes grouped by organization.
        Each item contains:
        - organization: basic fields (id, type, name, email, phone)
        - price_quotes: list of matching PriceQuote dicts for that organization
        """
        if not gross_weights:
            return []

        as_of = datetime.utcnow()

        # Build OR conditions for weights
        weight_conditions = [
            and_(
                PriceQuote.gross_weight_min <= float(w),
                PriceQuote.gross_weight_max >= float(w)
            )
            for w in gross_weights
        ]

        # Main query: PriceQuote + eager load Organization
        stmt = (
            select(PriceQuote)
            .join(PriceQuote.organization)  # makes organization available
            .options(joinedload(PriceQuote.organization))  # eager load to avoid N+1
            .where(
                PriceQuote.origin == origin,
                PriceQuote.destination == destination,
                # PriceQuote.container_size == container_size,
                
                # Weight condition (any weight matches the range)
                or_(*weight_conditions),
                
                # Validity
                or_(PriceQuote.valid_from.is_(None), PriceQuote.valid_from <= as_of),
                or_(PriceQuote.valid_to.is_(None), PriceQuote.valid_to >= as_of),
            )
        )

        # Optional filters
        if truck_type:
            stmt = stmt.where(PriceQuote.truck_type == truck_type)
        if axle_type:
            stmt = stmt.where(PriceQuote.axle_type == axle_type)

        if not include_draft:
            stmt = stmt.where(
                PriceQuote.status.not_in(["REJECTED", "CANCELLED"])
            )

        # Execute
        quotes = self.db.execute(stmt).scalars().all()

        # Group by organization_id in Python
        grouped: Dict[int, Dict[str, Any]] = {}

        for quote in quotes:
            org = quote.organization
            org_id = org.id

            if org_id not in grouped:
                grouped[org_id] = OrganizationPriceQuotesSchema(
                    organization=OrganizationPriceQoute(
                        id=org.id,
                        type=org.type,
                        name=org.name,
                        email=org.email,
                        phone=org.phone,
                        amount=quote.amount
                    ),
                    price_quotes=[],
                )
                # grouped[org_id] = {
                #     "organization": {
                #         "id": org.id,
                #         "type": org.type,
                #         "name": org.name,
                #         "email": org.email,
                #         "phone": org.phone,
                #     },
                #     "price_quotes": []
                # }
            
            if org_id in grouped[org_id]:
                org:OrganizationPriceQuotesSchema = grouped[org_id]
                org.organization.amount = min(org.organization.amount, quote.amount)


            # Add quote data
            """grouped[org_id]["price_quotes"].append({
                "id": quote.id,
                "origin": quote.origin,
                "destination": quote.destination,
                "gross_weight_min": quote.gross_weight_min,
                "gross_weight_max": quote.gross_weight_max,
                "truck_type": quote.truck_type,
                "container_size": quote.container_size,
                "axle_type": quote.axle_type,
                "amount": quote.amount,
                "currency": quote.currency,
                "valid_from": quote.valid_from.isoformat() if quote.valid_from else None,
                "valid_to": quote.valid_to.isoformat() if quote.valid_to else None,
                "status": quote.status,
            })"""
            
            grouped[org_id].price_quotes.append(
                PriceQuoteResponse(
                    id=quote.id,
                    origin=quote.origin,
                    destination=quote.destination,
                    gross_weight_min=quote.gross_weight_min,
                    gross_weight_max=quote.gross_weight_max,
                    truck_type=quote.truck_type,
                    container_size=quote.container_size,
                    axle_type=quote.axle_type,
                    amount=quote.amount,
                    currency=quote.currency,
                    valid_from=quote.valid_from,
                    valid_to=quote.valid_to,
                    status=quote.status,
                    organization_id=quote.organization_id
                )
            )
        
        # Sort quotes per organization by amount (optional)
        # for group in grouped.values():
        #     group["price_quotes"].sort(key=lambda q: q["amount"])

        # Convert to list (you can sort organizations by name if desired)
        result = list(grouped.values())
        # result.sort(key=lambda x: x["organization"].get("name", "").lower())

        return result

    def expire_active_quotes(self) -> int:
        """
        Bulk update:
        Sets status = INACTIVE
        Where status = ACTIVE and valid_to < now

        Returns number of affected rows
        """
        now = datetime.now(timezone.utc)

        stmt = (
            update(PriceQuote)
            .where(
                PriceQuote.status == PriceQuoteStatusEnum.ACTIVE,
                PriceQuote.valid_to.is_not(None),
                PriceQuote.valid_to < now
            )
            .values(status=PriceQuoteStatusEnum.INACTIVE)
            .execution_options(synchronize_session=False)
        )

        result = self.db.execute(stmt)
        self.db.commit()

        return result.rowcount or 0



    def get_proximity_and_availability(
        self,
        organization_ids: List[int],
        pickup_lat: float,
        pickup_lng: float,
    ) -> Dict[int, Dict[str, float]]:

        if not organization_ids:
            return {}

        pickup_point = func.ST_SetSRID(
            func.ST_MakePoint(pickup_lng, pickup_lat),
            4326,
        )

        eligible_trucks = (
            select(
                Truck.id,
                Truck.organization_id,
            )
            .where(
                Truck.organization_id.in_(organization_ids),
                Truck.status == TruckStatusEnum.ACTIVE,
                Truck.assigend.is_(False),
                Truck.deleted.is_(False),
            )
            .cte("eligible_trucks")
        )

        latest_location = (
            select(
                LocationLog.truck_id,
                LocationLog._coords_raw,
            )
            .join(
                eligible_trucks,
                eligible_trucks.c.id == LocationLog.truck_id,
            )
            .distinct(LocationLog.truck_id)
            .order_by(
                LocationLog.truck_id,
                LocationLog.gps_time.desc(),
            )
            .cte("latest_location")
        )

        distance_expr_meters = func.ST_DistanceSphere(
            latest_location.c._coords_raw,
            pickup_point,
        )

        stmt = (
            select(
                eligible_trucks.c.organization_id.label("org_id"),
                func.count(eligible_trucks.c.id).label(
                    "available_trucks"
                ),
                func.min(distance_expr_meters / 1000).label(
                    "nearest_distance"
                ),
            )
            .join(
                latest_location,
                latest_location.c.truck_id == eligible_trucks.c.id,
            )
            .group_by(eligible_trucks.c.organization_id)
        )

        rows = self.db.execute(stmt).all()

        result: Dict[int, Dict[str, float]] = {}

        for row in rows:
            result[row.org_id] = {
                "available_trucks": int(row.available_trucks),
                "nearest_distance": float(row.nearest_distance),
            }

        return result
