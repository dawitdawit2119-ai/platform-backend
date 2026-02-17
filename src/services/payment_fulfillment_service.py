from src.domain.enums.ship_item import ShipItemStatusEnum
from src.models.models import Payment
from src.repositories.dependencies import get_instance
from src.repositories.ship_item_repository import ShipItemRepository

ship_item_repo: ShipItemRepository = get_instance(ShipItemRepository)


#FIXME MAKE THIS SINGLETON
class PaymentFulfillmentService:

    def start_ship_items(self, payment: Payment) -> None:
        for ship_item in payment.ship_items:
            ship_item_repo.update(
                id=ship_item.id,
                obj_in={"status": ShipItemStatusEnum.STARTED}
             )
