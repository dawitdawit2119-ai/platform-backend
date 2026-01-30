from src.core.db.session import get_db
from src.models.models import Ship, ShipItem, Container, ShipItemContainer
from src.domain.enums.container import ContainerSizeEnum, ContainerTypeEnum, ContainerWeightUnitEnum, ContainerStatusEnum
from src.domain.enums.truck import TruckTypeEnum
from decimal import Decimal
from datetime import datetime, date

db = next(get_db())

# Check current ship item 1
ship_item = db.query(ShipItem).filter(ShipItem.id == 1).first()
if ship_item:
    print(f'Ship Item 1 found:')
    print(f'  Ship ID: {ship_item.ship_id}')
    print(f'  Transporter ID: {ship_item.transporter_id}')
    print(f'  Status: {ship_item.status}')
    print(f'  Computed Price: {ship_item.computed_price}')
else:
    print('Ship Item 1 not found')
    db.close()
    exit()

# Check existing containers
containers = db.query(Container).all()
print(f'\nExisting containers: {len(containers)}')
for container in containers:
    print(f'  Container ID: {container.id}, Number: {container.container_number}, Size: {container.container_size}')

# Create a new container for ship item 1
new_container = Container(
    organization_id=ship_item.transporter_id,  # Use transporter's organization
    container_number=f"CONT-SHIP1-{datetime.now().strftime('%Y%m%d%H%M%S')}",
    container_size=ContainerSizeEnum.TWENTY_FEET,
    container_type=ContainerTypeEnum.DRY,
    gross_weight=Decimal("18000.00"),
    gross_weight_unit=ContainerWeightUnitEnum.KG,
    tare_weight=Decimal("2300.00"),
    container_details={
        "seal_number": f"SEAL-{datetime.now().strftime('%Y%m%d%H%M%S')}", 
        "condition": "Good",
        "ship_item_id": ship_item.id
    },
    return_location_info={
        "facility": "Depot A", 
        "address": "Addis Ababa",
        "contact": "+25190000000"
    },
    recommended_truck_type=TruckTypeEnum.FLATBED,
    is_returning=False,
    status=ContainerStatusEnum.CREATED
)

db.add(new_container)
db.commit()
db.refresh(new_container)

print(f'\n✅ New container created:')
print(f'  Container ID: {new_container.id}')
print(f'  Container Number: {new_container.container_number}')
print(f'  Size: {new_container.container_size}')
print(f'  Type: {new_container.container_type}')
print(f'  Gross Weight: {new_container.gross_weight} KG')
print(f'  Status: {new_container.status}')

# Create relationship between ship item and container
ship_item_container = ShipItemContainer(
    ship_item_id=ship_item.id,
    container_id=new_container.id
)

db.add(ship_item_container)
db.commit()

print(f'\n✅ Ship Item - Container relationship created:')
print(f'  Ship Item ID: {ship_item.id}')
print(f'  Container ID: {new_container.id}')

# Verify the relationship
relationships = db.query(ShipItemContainer).filter(
    ShipItemContainer.ship_item_id == ship_item.id
).all()

print(f'\n📋 Current relationships for Ship Item 1:')
for rel in relationships:
    container = db.query(Container).filter(Container.id == rel.container_id).first()
    print(f'  Container ID: {container.id}, Number: {container.container_number}')

db.close()
print('\n🎯 Container successfully created and assigned to Ship Item 1!')
