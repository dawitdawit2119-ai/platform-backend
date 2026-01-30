from src.core.db.session import get_db
from src.models.models import Ship, User

db = next(get_db())

# Check if transporter ID 21 exists
transporter = db.query(User).filter(User.id == 21).first()
print(f'Transporter ID 21: {transporter.username if transporter else "Not found"}')

# Check ships related to this transporter
ships = db.query(Ship).filter(Ship.transporter_id == 21).all()
print(f'Ships with transporter_id 21: {len(ships)}')
for ship in ships:
    print(f'  Ship ID: {ship.id}, Shipper ID: {ship.shipper_id}, Transporter ID: {ship.transporter_id}')

# Check all ships to see if there are duplicates
all_ships = db.query(Ship).all()
print(f'Total ships in database: {len(all_ships)}')
for ship in all_ships:
    print(f'  Ship ID: {ship.id}, Organization ID: {ship.organization_id}, Shipper ID: {ship.shipper_id}')

# Check ship items for duplicates
from src.models.models import ShipItem
ship_items = db.query(ShipItem).filter(ShipItem.transporter_id == 21).all()
print(f'Ship items with transporter_id 21: {len(ship_items)}')
for item in ship_items:
    print(f'  Ship Item ID: {item.id}, Ship ID: {item.ship_id}, Transporter ID: {item.transporter_id}')

db.close()
