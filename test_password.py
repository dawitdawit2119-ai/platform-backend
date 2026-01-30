from src.core.db.session import get_db
from src.models.models import User
from src.core.security.password import verify_password

db = next(get_db())
user = db.query(User).filter(User.username == 'transporter1').first()
if user:
    print(f'User found: {user.username}')
    print(f'Password hash: {user.password[:50]}...')
    
    # Test password verification
    test_passwords = ['transport123', 'admin12345', 'shipper12345']
    for pwd in test_passwords:
        result = verify_password(pwd, user.password)
        print(f'Password "{pwd}" verification: {result}')
else:
    print('User not found')
db.close()
