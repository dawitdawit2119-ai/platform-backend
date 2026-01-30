from src.core.db.session import get_db
from src.models.models import User, Ship, ShipItem

db = next(get_db())

# Find the correct transporter user
transporter = db.query(User).filter(User.username == 'transporter1').first()
print(f'Transporter: {transporter.username} (ID: {transporter.id})')

# Check ship items assigned to this transporter
ship_items = db.query(ShipItem).filter(ShipItem.transporter_id == transporter.organization_id).all()
print(f'Ship items for transporter org {transporter.organization_id}: {len(ship_items)}')

# Get unique ship IDs from these ship items
ship_ids = list(set([item.ship_id for item in ship_items]))
print(f'Ships assigned to transporter: {ship_ids}')

# Check ship details
for ship_id in ship_ids:
    ship = db.query(Ship).filter(Ship.id == ship_id).first()
    print(f'Ship ID: {ship.id}, Status: {ship.status}, Origin: {ship.origin}, Destination: {ship.destination}')

# Check if there are any duplicate ship records
all_ships = db.query(Ship).all()
print(f'Total ships in database: {len(all_ships)}')
for ship in all_ships:
    print(f'  Ship ID: {ship.id}, Organization ID: {ship.organization_id}')

db.close()
