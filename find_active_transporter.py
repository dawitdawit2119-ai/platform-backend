import os
import sys
from sqlalchemy import create_engine, text
from src.core.settings.settings import settings

try:
    engine = create_engine(settings.database_url)
    with engine.connect() as conn:
        
        print('🔍 Finding transporters with actual ship items...')
        
        # Check all transporters with ship items
        result = conn.execute(text('''
            SELECT DISTINCT si.transporter_id, COUNT(si.id) as item_count
            FROM ship_item si
            WHERE si.transporter_id IS NOT NULL
            GROUP BY si.transporter_id
            ORDER BY item_count DESC
            LIMIT 5
        '''))
        transporters = result.fetchall()
        
        print(f'🚚 Transporters with ship items:')
        for transporter in transporters:
            print(f'  Transporter {transporter[0]}: {transporter[1]} items')
        
        if transporters:
            # Use the first transporter with items
            active_transporter_id = transporters[0][0]
            print(f'\n🎯 Using Transporter {active_transporter_id} instead of 74')
            
            # Get their ships
            result = conn.execute(text(f'''
                SELECT DISTINCT si.ship_id, s.shipper_id, s.status
                FROM ship_item si
                JOIN ship s ON si.ship_id = s.id
                WHERE si.transporter_id = {active_transporter_id}
            '''))
            ships = result.fetchall()
            
            print(f'\n🚢 Ships for Transporter {active_transporter_id}:')
            for ship in ships:
                print(f'  Ship {ship[0]}: Shipper {ship[1]}, Status: {ship[2]}')
                
                # Add documents to this ship
                conn.execute(text(f'DELETE FROM ship_document WHERE ship_id = {ship[0]}'))
                conn.execute(text(f'''
                    INSERT INTO ship_document (ship_id, document_type, file_path, file_ext, status, deleted, created_at, updated_at)
                    VALUES ({ship[0]}, 'BILL_OF_LADING', 'https://www.wto.org/english/res_e/booksp/cff/cffwto22e.pdf', 'pdf', 'approved', false, NOW(), NOW())
                '''))
                conn.execute(text(f'''
                    INSERT INTO ship_document (ship_id, document_type, file_path, file_ext, status, deleted, created_at, updated_at)
                    VALUES ({ship[0]}, 'PACKING_LIST', 'https://www.adobe.com/content/dam/acom/en/devnet/acrobat/pdfs/pdf_open_parameters.pdf', 'pdf', 'approved', false, NOW(), NOW())
                '''))
                
                # Update shipment details
                conn.execute(text(f'''
                    UPDATE ship 
                    SET shipment_details = '{{\"bill_of_lading_number\": \"BL-2026-{ship[0]}\", \"pickup_number\": \"PU-2026-{ship[0]}\", \"delivery_number\": \"DL-2026-{ship[0]}\"}}'::jsonb
                    WHERE id = {ship[0]}
                '''))
                
                print(f'  ✅ Added documents to Ship {ship[0]}')
            
            conn.commit()
            print(f'\n🎯 Test the API:')
            print(f'   GET /api/v1/ship/transporter/{active_transporter_id}?per_page=100')
            print(f'   You should now see documents!')
        
except Exception as e:
    print(f'❌ Error: {e}')
