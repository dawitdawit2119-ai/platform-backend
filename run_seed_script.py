import os
import sys
from sqlalchemy import create_engine, text
from src.core.settings.settings import settings

try:
    engine = create_engine(settings.database_url)
    with engine.connect() as conn:
        
        print('🔧 Running SQL script to seed Bill of Lading and Packing List documents for Ship 21...')
        
        # Create ship 21 if it doesn't exist (using shipper organization ID 1)
        result = conn.execute(text("""
            INSERT INTO ship (id, shipper_id, organization_id, origin, destination, pickup_date, delivery_date, status, deleted, pickup_facility, delivery_facility, shipment_details, created_at, updated_at)
            VALUES (21, 1, 1, 'ADDIS_ABABA', 'DJIBOUTI', NOW(), NOW() + INTERVAL '5 days', 'ALLOCATED', false, 
            '{"country": "Ethiopia", "region": "Addis Ababa", "name": "Addis Ababa Warehouse", "address": "Bole Road, Addis Ababa", "contact_name": "Warehouse Manager", "contact_phone_number": "+251911000000", "contact_email": "warehouse@company.com"}'::jsonb,
            '{"country": "Djibouti", "region": "Djibouti City", "name": "Djibouti Port Facility", "address": "Port Road, Djibouti City", "contact_name": "Port Manager", "contact_phone_number": "+253213000000", "contact_email": "port@company.com"}'::jsonb,
            '{"bill_of_lading_number": "BL-2026-0021", "pickup_number": "PU-2026-0021", "delivery_number": "DL-2026-0021"}'::jsonb,
            NOW(), NOW())
            ON CONFLICT (id) DO NOTHING
        """))
        print('✅ Ship 21 created/updated')
        
        # Clear existing documents
        result = conn.execute(text('DELETE FROM ship_document WHERE ship_id = 21'))
        print(f'🗑️  Cleared {result.rowcount} existing documents')
        
        # Create Bill of Lading document
        result = conn.execute(text("""
            INSERT INTO ship_document (ship_id, document_type, file_path, file_ext, status, deleted, created_at, updated_at)
            VALUES (21, 'BILL_OF_LADING', 'https://www.wto.org/english/res_e/booksp/cff/cffwto22e.pdf', 'pdf', 'approved', false, NOW(), NOW())
            RETURNING id
        """))
        bol_id = result.fetchone()[0]
        print(f'✅ Created Bill of Lading document (ID: {bol_id})')
        
        # Create Packing List document
        result = conn.execute(text("""
            INSERT INTO ship_document (ship_id, document_type, file_path, file_ext, status, deleted, created_at, updated_at)
            VALUES (21, 'PACKING_LIST', 'https://www.adobe.com/content/dam/acom/en/devnet/acrobat/pdfs/pdf_open_parameters.pdf', 'pdf', 'approved', false, NOW(), NOW())
            RETURNING id
        """))
        pl_id = result.fetchone()[0]
        print(f'✅ Created Packing List document (ID: {pl_id})')
        
        # Create additional document
        result = conn.execute(text("""
            INSERT INTO ship_document (ship_id, document_type, file_path, file_ext, status, deleted, created_at, updated_at)
            VALUES (21, 'OTHER', 'https://www.un.org/en/development/desa/pubs/content/pdfs/psa_2021_1.pdf', 'pdf', 'approved', false, NOW(), NOW())
            RETURNING id
        """))
        other_id = result.fetchone()[0]
        print(f'✅ Created Other document (ID: {other_id})')
        
        conn.commit()
        
        # Verify the documents
        result = conn.execute(text("""
            SELECT 
                sd.id,
                sd.document_type,
                sd.file_path,
                sd.status,
                s.shipment_details
            FROM ship_document sd
            JOIN ship s ON sd.ship_id = s.id
            WHERE sd.ship_id = 21
            ORDER BY sd.id
        """))
        
        print('\n📋 Documents for Ship 21:')
        for row in result:
            print(f'  📄 {row.document_type}: {row.file_path} (Status: {row.status})')
        
        print('\n📝 Shipment Details:')
        print(f'  {row.shipment_details}')
        
        print('\n🎉 Successfully seeded documents for Ship 21!')
        print('\n🎯 Test the API:')
        print('   GET /api/v1/ship/transporter/21?per_page=100')
        print('   You should now see the documents in the ship_documents array!')
        
except Exception as e:
    print(f'❌ Error: {e}')
