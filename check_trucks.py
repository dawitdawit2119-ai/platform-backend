from src.core.db.session import get_db
from src.models.models import Truck, ShipItem

db = next(get_db())

# Check available trucks
trucks = db.query(Truck).all()
print(f'Available trucks in database:')
for truck in trucks:
    print(f'  Truck ID: {truck.id}, Plate: {truck.plate_number}, Type: {truck.truck_type}, Status: {truck.status}, Org ID: {truck.organization_id}')

# Check ship item 1
ship_item = db.query(ShipItem).filter(ShipItem.id == 1).first()
if ship_item:
    print(f'\nShip Item 1:')
    print(f'  Ship ID: {ship_item.ship_id}')
    print(f'  Transporter ID: {ship_item.transporter_id}')
    print(f'  Current Truck ID: {ship_item.truck_id}')
    print(f'  Status: {ship_item.status}')
else:
    print('Ship Item 1 not found')

# Check if truck ID 4 exists
truck_4 = db.query(Truck).filter(Truck.id == 4).first()
if truck_4:
    print(f'\nTruck ID 4 found:')
    print(f'  Plate: {truck_4.plate_number}')
    print(f'  Type: {truck_4.truck_type}')
    print(f'  Status: {truck_4.status}')
    print(f'  Organization ID: {truck_4.organization_id}')
else:
    print('\n❌ Truck ID 4 does not exist!')

# Check if truck belongs to same transporter organization
if ship_item and truck_4:
    if ship_item.transporter_id == truck_4.organization_id:
        print(f'\n✅ Truck 4 belongs to the same transporter organization')
    else:
        print(f'\n❌ Truck 4 belongs to different organization!')
        print(f'   Ship Item Transporter Org: {ship_item.transporter_id}')
        print(f'   Truck 4 Organization: {truck_4.organization_id}')

db.close()
