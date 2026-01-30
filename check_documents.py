from src.core.db.session import get_db
from src.models.models import Truck, Document
from src.domain.enums.document import DocumentTypeEnum, DocumentStatusEnum

db = next(get_db())

# Check documents for Truck 4
truck_4_docs = db.query(Document).filter(
    Document.truck_id == 4,
    Document.document_type == DocumentTypeEnum.LIBRE,
    Document.status == DocumentStatusEnum.APPROVED
).all()

print(f'LIBRE documents for Truck 4: {len(truck_4_docs)}')
for doc in truck_4_docs:
    print(f'  Document ID: {doc.id}, Type: {doc.document_type}, Status: {doc.status}')

# Check all documents for Truck 4
all_truck_4_docs = db.query(Document).filter(Document.truck_id == 4).all()
print(f'\nAll documents for Truck 4: {len(all_truck_4_docs)}')
for doc in all_truck_4_docs:
    print(f'  Document ID: {doc.id}, Type: {doc.document_type}, Status: {doc.status}')

# Check documents for Truck 3 (which is already assigned)
truck_3_docs = db.query(Document).filter(
    Document.truck_id == 3,
    Document.document_type == DocumentTypeEnum.LIBRE,
    Document.status == DocumentStatusEnum.APPROVED
).all()

print(f'\nLIBRE documents for Truck 3: {len(truck_3_docs)}')
for doc in truck_3_docs:
    print(f'  Document ID: {doc.id}, Type: {doc.document_type}, Status: {doc.status}')

# Check all documents for Truck 3
all_truck_3_docs = db.query(Document).filter(Document.truck_id == 3).all()
print(f'\nAll documents for Truck 3: {len(all_truck_3_docs)}')
for doc in all_truck_3_docs:
    print(f'  Document ID: {doc.id}, Type: {doc.document_type}, Status: {doc.status}')

db.close()
