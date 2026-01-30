from src.core.db.session import get_db
from src.models.models import Document
from src.domain.enums.document import DocumentEntityType, DocumentStatusEnum, DocumentTypeEnum
from uuid import uuid4

db = next(get_db())

# Create LIBRE document for Truck 4
truck_4_libre = Document(
    organization_id=54,  # Transporter organization ID
    document_type=DocumentTypeEnum.LIBRE,
    entity_type=DocumentEntityType.TRUCK,
    truck_id=4,
    status=DocumentStatusEnum.APPROVED,
    file_path=f"/documents/truck/4/libre_{uuid4()}.pdf",
    file_ext="pdf"
)

db.add(truck_4_libre)
db.commit()
db.refresh(truck_4_libre)

print(f'✅ LIBRE document created for Truck 4:')
print(f'  Document ID: {truck_4_libre.id}')
print(f'  Truck ID: {truck_4_libre.truck_id}')
print(f'  Document Type: {truck_4_libre.document_type}')
print(f'  Status: {truck_4_libre.status}')
print(f'  File Path: {truck_4_libre.file_path}')

# Verify the document was created
docs = db.query(Document).filter(
    Document.truck_id == 4,
    Document.document_type == DocumentTypeEnum.LIBRE
).all()

print(f'\n📋 LIBRE documents for Truck 4 after creation: {len(docs)}')
for doc in docs:
    print(f'  Document ID: {doc.id}, Status: {doc.status}')

db.close()
print('\n🎯 Truck 4 now has the required LIBRE document and can be assigned to ship items!')
