from typing import Optional
from sqlalchemy import and_, select, func, or_
from src.models.models import PriceQuote, Container, Organization
from datetime import datetime, timezone
from src.repositories.base_repository import BaseRepository
from src.domain.enums.price_quote import PriceQuoteStatusEnum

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
        containers_stmt = select(Container).where(Container.ship_id == shipment_id)
        containers = self.db.scalars(containers_stmt).all()
        if not containers:
            return [], 0  # No containers, return empty

        container_sizes = [c.container_size for c in containers]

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
                PriceQuote.container_size.in_(container_sizes),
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


