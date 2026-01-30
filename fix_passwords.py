from src.core.db.session import get_db
from src.models.models import User
from src.core.security.password import hash_password

db = next(get_db())

# Update transporter password with correct bcrypt hash
transporter_user = db.query(User).filter(User.username == 'transporter1').first()
if transporter_user:
    transporter_user.password = hash_password('transport123')
    db.commit()
    print(f'Updated password for {transporter_user.username}')

# Update admin password with correct bcrypt hash
admin_user = db.query(User).filter(User.username == 'admin').first()
if admin_user:
    admin_user.password = hash_password('admin12345')
    db.commit()
    print(f'Updated password for {admin_user.username}')

# Update shipper password with correct bcrypt hash
shipper_user = db.query(User).filter(User.username == 'shipper1').first()
if shipper_user:
    shipper_user.password = hash_password('shipper12345')
    db.commit()
    print(f'Updated password for {shipper_user.username}')

db.close()
print('All passwords updated with correct bcrypt hashes!')
