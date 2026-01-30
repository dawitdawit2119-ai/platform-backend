from src.core.db.session import get_db
from src.models.models import Ship
from src.domain.enums.document import ShipDocumentTypeEnum

db = next(get_db())

# Check all ships
ships = db.query(Ship).all()
print(f'Available ships in database:')
for ship in ships:
    print(f'  Ship ID: {ship.id}, Organization ID: {ship.organization_id}, Status: {ship.status}')
    print(f'    Origin: {ship.origin}, Destination: {ship.destination}')

# Check existing ship documents
from src.models.models import ShipDocument
ship_docs = db.query(ShipDocument).all()
print(f'\nExisting ship documents:')
for doc in ship_docs:
    print(f'  Document ID: {doc.id}, Ship ID: {doc.ship_id}, Type: {doc.document_type}, Status: {doc.status}')

# Check available document types for ships
print(f'\nAvailable ship document types:')
for doc_type in ShipDocumentTypeEnum:
    print(f'  {doc_type.name}: {doc_type.value}')

db.close()

print(f'\n📋 Correct POD Upload Endpoints:')
print(f'For Ship ID 21: POST /api/v1/ship/21/documents')
print(f'Form data needed:')
print(f'  - document_type: PROOF_OF_DELIVERY (or other valid types)')
print(f'  - file: [upload file]')
