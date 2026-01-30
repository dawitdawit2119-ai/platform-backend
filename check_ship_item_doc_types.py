from src.domain.enums.ship_item import ShipItemDocumentTypeEnum

print('Available ship item document types:')
for doc_type in ShipItemDocumentTypeEnum:
    print(f'  {doc_type.name}: {doc_type.value}')

print(f'\n🎯 For POD upload, use: PROOF_OF_DELIVERY')
print(f'📋 Correct endpoint: POST /api/v1/ship-item/1/documents')
print(f'📝 Form data:')
print(f'   document_type: PROOF_OF_DELIVERY')
print(f'   file: [your POD file]')
