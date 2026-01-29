from reportlab.lib.pagesizes import letter, A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from io import BytesIO
from decimal import Decimal


def render_pdf_reportlab(context: dict) -> bytes:
    """
    Render PDF using ReportLab (alternative to WeasyPrint)
    This doesn't require external system libraries.
    """
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4)
    
    # Get styles
    styles = getSampleStyleSheet()
    
    # Custom styles
    title_style = ParagraphStyle(
        'CustomTitle',
        parent=styles['Heading1'],
        fontSize=24,
        spaceAfter=30,
        alignment=TA_CENTER,
        textColor=colors.darkblue
    )
    
    heading_style = ParagraphStyle(
        'CustomHeading',
        parent=styles['Heading2'],
        fontSize=16,
        spaceAfter=12,
        textColor=colors.darkblue
    )
    
    # Build story
    story = []
    
    # Title
    story.append(Paragraph("PAYMENT RECEIPT", title_style))
    story.append(Spacer(1, 20))
    
    # Receipt Info
    receipt_data = [
        ["Receipt Number:", context['receipt_number']],
        ["Date:", context['generated_at'].strftime('%B %d, %Y')],
        ["Transaction ID:", context['transaction_receipt']],
        ["Payment Method:", context['payment_method'].title()],
        ["Payment Type:", context['payment_type'].title()],
        ["Payment Date:", context['payment_date'].strftime('%B %d, %Y %H:%M')],
    ]
    
    receipt_table = Table(receipt_data, colWidths=[2*inch, 4*inch])
    receipt_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.lightgrey),
        ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 0), (-1, -1), 10),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
        ('BACKGROUND', (1, 0), (1, -1), colors.beige),
        ('GRID', (0, 0), (-1, -1), 1, colors.black)
    ]))
    
    story.append(receipt_table)
    story.append(Spacer(1, 20))
    
    # Ship Items
    story.append(Paragraph("Shipment Items", heading_style))
    
    if context['items']:
        items_data = [["Ship Item ID", "Origin", "Destination", "Amount"]]
        
        for item in context['items']:
            items_data.append([
                f"#{item['ship_item_id']}",
                item.get('origin', 'N/A'),
                item.get('destination', 'N/A'),
                f"{item['computed_price']:.2f} ETB"
            ])
        
        items_table = Table(items_data, colWidths=[1*inch, 2*inch, 2*inch, 1.5*inch])
        items_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.grey),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 12),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(items_table)
    else:
        story.append(Paragraph("No items found for this payment.", styles['Normal']))
    
    story.append(Spacer(1, 20))
    
    # Totals
    totals_data = [
        ["Subtotal:", f"{context['totals']['subtotal']:.2f} ETB"],
        ["VAT (15%):", f"{context['totals']['vat']:.2f} ETB"],
        ["Total Amount:", f"{context['totals']['total']:.2f} ETB"]
    ]
    
    totals_table = Table(totals_data, colWidths=[3*inch, 2*inch])
    totals_table.setStyle(TableStyle([
        ('ALIGN', (0, 0), (-1, -1), 'RIGHT'),
        ('FONTNAME', (0, 0), (-1, -2), 'Helvetica'),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 12),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('TEXTCOLOR', (0, -1), (-1, -1), colors.darkblue),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, -1), (-1, -1), 14),
    ]))
    
    story.append(totals_table)
    story.append(Spacer(1, 30))
    
    # Footer
    story.append(Paragraph("Payment Status: <b>PAID</b>", styles['Normal']))
    story.append(Spacer(1, 10))
    story.append(Paragraph("Thank you for your business!", styles['Normal']))
    story.append(Paragraph(f"This receipt was automatically generated on {context['generated_at'].strftime('%B %d, %Y at %I:%M %p')}", styles['Normal']))
    
    # Build PDF
    doc.build(story)
    buffer.seek(0)
    
    return buffer.getvalue()
