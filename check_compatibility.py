from src.core.db.session import get_db
from src.models.models import ShipItem, Container
from src.domain.enums.container import ContainerSizeEnum
from src.domain.enums.truck import TruckTypeEnum

db = next(get_db())

# Check ship item 1 and its containers
ship_item = db.query(ShipItem).filter(ShipItem.id == 1).first()
if ship_item:
    print(f'Ship Item 1 containers:')
    
    # Get containers through ShipItemContainer relationship
    from src.models.models import ShipItemContainer
    relationships = db.query(ShipItemContainer).filter(ShipItemContainer.ship_item_id == ship_item.id).all()
    
    has_40ft = False
    for rel in relationships:
        container = db.query(Container).filter(Container.id == rel.container_id).first()
        if container:
            print(f'  Container ID: {container.id}, Number: {container.container_number}, Size: {container.container_size}')
            if container.container_size == ContainerSizeEnum.FORTY_FEET:
                has_40ft = True
    
    print(f'\nHas 40ft container: {has_40ft}')
    
    # Check truck 4 type
    from src.models.models import Truck
    truck_4 = db.query(Truck).filter(Truck.id == 4).first()
    if truck_4:
        print(f'Truck 4 type: {truck_4.truck_type}')
        
        if has_40ft and truck_4.truck_type != TruckTypeEnum.FLATBED:
            print('❌ ISSUE: Ship item has 40ft container but Truck 4 is not FLATBED!')
        else:
            print('✅ Truck type is compatible with containers')

db.close()
