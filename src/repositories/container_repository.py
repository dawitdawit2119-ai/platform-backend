from typing import Dict, List, Optional
from sqlalchemy import select
from src.domain.enums.container import ContainerSizeEnum
from src.models.models import Container, ShipItem
from src.repositories.base_repository import BaseRepository
from sqlalchemy.orm import selectinload
from itertools import combinations
from typing import List

class ContainerRepository(BaseRepository[Container]):
    model = Container

    def get_container_by_ship_id(self, ship_id: int)-> List[Container]:

        # Step 1: Fetch containers for this shipment
        containers_stmt = select(Container).where(Container.ship_id == ship_id).options(selectinload(Container.ship))
        return self.db.scalars(containers_stmt).all()
    



    def process_mixed_containers(
        self,
        containers_list: List[Container],
        weight_precision: int = 2
    ) -> List[float]:
        """
        Returns a single flat list containing:
        1. All 40ft gross weights
        2. All 20ft individual gross weights
        3. All possible pairwise sums of 20ft gross weights
        """

        # Separate containers by size
        twenty_ft = [
            c for c in containers_list
            if c.container_size == ContainerSizeEnum.TWENTY_FEET
        ]
        forty_ft = [
            c for c in containers_list
            if c.container_size == ContainerSizeEnum.FORTY_FEET
        ]

        result: List[float] = []

        # 1. 40ft weights
        for c in forty_ft:
            result.append(round(c.gross_weight, weight_precision))

        # 2. Individual 20ft weights
        twenty_weights = [
            round(c.gross_weight, weight_precision)
            for c in twenty_ft
        ]
        result.extend(twenty_weights)

        # 3. Pairwise sums of 20ft containers
        for c1, c2 in combinations(twenty_ft, 2):
            pair_sum = round(
                c1.gross_weight + c2.gross_weight,
                weight_precision
            )
            result.append(pair_sum)

        return result
    
    
    def process_mixed_containers1(
            self,
        containers_list: List[Container],
        weight_precision: int = 2
    ) -> List[float]:
        """
        Returns a single flat list containing:
        1. All 40ft gross weights
        2. All 20ft individual gross weights
        3. All possible pairwise sums of 20ft gross weights

        Output format matches exactly:
        [24567.50, 26890.00, 31245.75, 8560.00, 8740.50, 9200.00, 9455.25, 10120.00,
        17300.50, 17760.00, 18015.25, 18680.00, 17940.50, 18195.75, 18860.50,
        18655.25, 19320.00, 19575.25]
        """
        # Separate containers by size
        twenty_ft = [c for c in containers_list if c.container_size == ContainerSizeEnum.TWENTY_FEET]
        forty_ft  = [c for c in containers_list if c.container_size == ContainerSizeEnum.FORTY_FEET]

        # 1. 40ft weights first
        result = [round(c.gross_weight, weight_precision) for c in forty_ft]

        # 2. Then all individual 20ft weights
        twenty_weights = [round(c.gross_weight, weight_precision) for c in twenty_ft]
        result.extend(twenty_weights)

        # 3. Then all possible pair sums of 20ft (using combinations)
        if len(twenty_ft) >= 2:
            for c1, c2 in self.process_mixed_containers(twenty_ft, 2):
                pair_sum = round(c1["gross_weight"] + c2["gross_weight"], weight_precision)
                result.append(pair_sum)

        return result

    def process_mixed_containers_with_detail(
            self,
        containers_list: List[Container],
        weight_precision: int = 2) -> Dict:
        
        """
        Process a mixed list of 20ft and 40ft containers:
        - Separates by size
        - Lists individual gross weights
        - Generates ALL possible unique pair combinations for 20ft only
        """
        # Separate by size
        twenty_ft = [c for c in containers_list if c["size"] == ContainerSizeEnum.TWENTY_FEET]
        forty_ft  = [c for c in containers_list if c["size"] == ContainerSizeEnum.FORTY_FEET]

        # Sort by id for consistent output
        twenty_ft.sort(key=lambda c: c["id"])
        forty_ft.sort(key=lambda c: c["id"])

        # ── 40ft: just list individual weights ──
        forty_weights = [(c["id"], round(c["gross_weight"], weight_precision)) for c in forty_ft]

        # ── 20ft: list individual + all possible pairs ──
        twenty_individual = [(c["id"], round(c["gross_weight"], weight_precision)) for c in twenty_ft]

        twenty_pairs = []
        if len(twenty_ft) >= 2:
            for (c1, c2) in self.process_mixed_containers_with_detail(twenty_ft, 2):
                id1, id2 = min(c1["id"], c2["id"]), max(c1["id"], c2["id"])
                w1 = round(c1["gross_weight"], weight_precision)
                w2 = round(c2["gross_weight"], weight_precision)
                total = round(w1 + w2, weight_precision)
                twenty_pairs.append(((id1, w1), (id2, w2), total))

            # Sort pairs: first by smaller id, then by second id
            twenty_pairs.sort(key=lambda x: (x[0][0], x[1][0]))

        return {
            "forty_ft": forty_weights,
            "twenty_ft_individual": twenty_individual,
            "twenty_ft_pairs": twenty_pairs,
            "twenty_ft_count": len(twenty_ft),
            "forty_ft_count": len(forty_ft),
        }


    def get_containers_for_ship_item(
            self,
        ship_item_id: int
    ) -> list[Container]:
        """
        Returns all containers linked to the given ship_item_id
        """
        stmt = (
            select(Container)
            .join(
                ShipItem.containers.property.secondary,  # ← the association table
                Container.id == ShipItem.containers.property.secondary.c.container_id
            )
            .where(ShipItem.id == ship_item_id)
            # Optional: eager load if you need other relations later
            # .options(selectinload(Container.ship_item_documents))
        )

        result = self.db.execute(stmt)
        return result.scalars().all()



    def is_container_number_duplicate_in_ship(
        self,
        ship_id: int,
        container_number: str,
        exclude_container_id: Optional[int] = None,
    ) -> bool:
        stmt = select(Container).where(
            Container.ship_id == ship_id,
            Container.container_number == container_number,
            Container.deleted.is_(False),
        )
        if exclude_container_id:
            stmt = stmt.where(Container.id != exclude_container_id)

        existing = self.db.scalars(stmt).first()
        return existing is not None