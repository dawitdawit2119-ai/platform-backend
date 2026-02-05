import os
import sys
from sqlalchemy import create_engine, text
from src.core.settings.settings import settings

try:
    engine = create_engine(settings.database_url)
    with engine.connect() as conn:
        
        print('🔍 Finding what ships Transporter 74 actually has access to...')
        
        # Check all ship items for transporter 74
        result = conn.execute(text('''
            SELECT si.id, si.ship_id, si.transporter_id, s.shipper_id, s.status
            FROM ship_item si
            JOIN ship s ON si.ship_id = s.id
            WHERE si.transporter_id = 74
            ORDER BY si.ship_id
        '''))
        items = result.fetchall()
        
        print(f'📦 Ship items for Transporter 74:')
        for item in items:
            print(f'  Item {item[0]}: Ship {item[1]}, Shipper {item[3]}, Status: {item[4]}')
        
        # Get unique ship IDs
        ship_ids = list(set([item[1] for item in items]))
        print(f'\n🚢 Ships Transporter 74 can access: {ship_ids}')
        
        # Add documents to one of these ships instead
        if ship_ids:
            target_ship_id = ship_ids[0]
            print(f'\n🎯 Adding documents to Ship {target_ship_id} instead...')
            
            # Clear existing documents for this ship
            conn.execute(text(f'DELETE FROM ship_document WHERE ship_id = {target_ship_id}'))
            
            # Add documents to this ship
            conn.execute(text(f'''
                INSERT INTO ship_document (ship_id, document_type, file_path, file_ext, status, deleted, created_at, updated_at)
                VALUES ({target_ship_id}, 'BILL_OF_LADING', 'https://www.wto.org/english/res_e/booksp/cff/cffwto22e.pdf', 'pdf', 'approved', false, NOW(), NOW())
            '''))
            conn.execute(text(f'''
                INSERT INTO ship_document (ship_id, document_type, file_path, file_ext, status, deleted, created_at, updated_at)
                VALUES ({target_ship_id}, 'PACKING_LIST', 'https://www.adobe.com/content/dam/acom/en/devnet/acrobat/pdfs/pdf_open_parameters.pdf', 'pdf', 'approved', false, NOW(), NOW())
            '''))
            
            conn.commit()
            print(f'✅ Added documents to Ship {target_ship_id}')
            
            # Update shipment details
            conn.execute(text(f'''
                UPDATE ship 
                SET shipment_details = '{{\"bill_of_lading_number\": \"BL-2026-{target_ship_id}\", \"pickup_number\": \"PU-2026-{target_ship_id}\", \"delivery_number\": \"DL-2026-{target_ship_id}\"}}'::jsonb
                WHERE id = {target_ship_id}
            '''))
            conn.commit()
            print(f'✅ Updated shipment details for Ship {target_ship_id}')
            
            print(f'\n🎯 Test the API:')
            print(f'   GET /api/v1/ship/transporter/74?per_page=100')
            print(f'   You should now see documents for Ship {target_ship_id}!')
        
except Exception as e:
    print(f'❌ Error: {e}')
