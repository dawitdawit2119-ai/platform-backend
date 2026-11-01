"""
Per-event notification templates (Amharic + English) and Telegram bot texts.

Templates are Jinja2 strings rendered in a sandbox. Each event has, per language:
    "text"     -> SMS body and default Telegram / email body (keep SMS <= 160 chars in English;
                  Amharic SMS is UCS-2, so 70 chars/segment - keep it short too)
    "subject"  -> email subject
    "telegram" -> optional longer Telegram body (defaults to "text")

Missing language -> English. Missing context values render as empty strings.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional

from jinja2 import ChainableUndefined
from jinja2.sandbox import SandboxedEnvironment

from src.services.notifications import NotificationEvent as E

SUPPORTED_LANGUAGES = ("am", "en")

# ---------------------------------------------------------------------------
# Label translations
# ---------------------------------------------------------------------------
STATUS_LABELS: Dict[str, Dict[str, str]] = {
    "en": {
        "created": "created",
        "price_requested": "price requested",
        "priced": "priced",
        "accepted_by_shipper": "accepted",
        "rejected_by_shipper": "rejected",
        "allocated": "allocated to transporters",
        "ready_for_pickup": "ready for pickup",
        "in_transit": "in transit",
        "delivered": "delivered",
        "completed": "completed",
        "started": "started",
        "picked_up": "picked up",
    },
    "am": {
        "created": "ተመዝግቧል",
        "price_requested": "ዋጋ ተጠይቋል",
        "priced": "ዋጋ ወጥቶለታል",
        "accepted_by_shipper": "ተቀባይነት አግኝቷል",
        "rejected_by_shipper": "ውድቅ ተደርጓል",
        "allocated": "ለትራንስፖርተር ተመድቧል",
        "ready_for_pickup": "ለመጫን ዝግጁ ነው",
        "in_transit": "በጉዞ ላይ ነው",
        "delivered": "ደርሷል",
        "completed": "ተጠናቋል",
        "started": "ተጀምሯል",
        "picked_up": "ተጭኗል",
    },
}

LOCATION_LABELS_AM: Dict[str, str] = {
    "Addis Ababa": "አዲስ አበባ",
    "Adama": "አዳማ",
    "Dukem": "ዱከም",
    "Bishoftu": "ቢሾፍቱ",
    "Hawassa": "ሀዋሳ",
    "Shashemene": "ሻሸመኔ",
    "Djibouti": "ጅቡቲ",
    "debre_zeit": "ደብረ ዘይት",
    "Djibouti Port": "ጅቡቲ ወደብ",
    "Galafi": "ጋላፊ",
    "Modjo": "ሞጆ",
}

MILESTONE_LABELS: Dict[str, Dict[str, str]] = {
    "en": {
        "port_gate_out": "Djibouti port gate-out",
        "galafi_border": "Galafi border",
        "modjo_dry_port": "Modjo dry port",
        "customs_clearance": "customs clearance",
        "customs_cleared": "customs cleared",
        "picked_up": "pickup",
        "delivered": "delivery point",
    },
    "am": {
        "port_gate_out": "ከጅቡቲ ወደብ መውጫ",
        "galafi_border": "ጋላፊ ድንበር",
        "modjo_dry_port": "ሞጆ ደረቅ ወደብ",
        "customs_clearance": "የጉምሩክ ማጣሪያ",
        "customs_cleared": "ጉምሩክ ተጠናቋል",
        "picked_up": "መጫኛ ቦታ",
        "delivered": "መድረሻ ቦታ",
    },
}

DOCUMENT_LABELS: Dict[str, Dict[str, str]] = {
    "en": {
        "trade_licence": "trade licence",
        "authorised_contact_person_company_id": "contact person ID",
        "libre": "libre",
        "driver_id": "driver ID",
        "driver_license": "driving licence",
        "insurance": "insurance",
        "proof_of_payment": "proof of payment",
        "bill_of_lading": "bill of lading",
        "packing_list": "packing list",
        "commission_receipt": "commission payment receipt",
        "other": "document",
    },
    "am": {
        "trade_licence": "የንግድ ፈቃድ",
        "authorised_contact_person_company_id": "የተወካይ መታወቂያ",
        "libre": "ሊብሬ",
        "driver_id": "የሹፌር መታወቂያ",
        "driver_license": "መንጃ ፈቃድ",
        "insurance": "ኢንሹራንስ",
        "proof_of_payment": "የክፍያ ማረጋገጫ",
        "bill_of_lading": "የጭነት ማስረጃ (ቢል ኦፍ ሌዲንግ)",
        "packing_list": "የዕቃ ዝርዝር (ፓኪንግ ሊስት)",
        "commission_receipt": "የኮሚሽን ክፍያ ደረሰኝ",
        "other": "ሰነድ",
    },
}

CUSTOMS_LABELS: Dict[str, Dict[str, str]] = {
    "en": {},
    "am": {
        "pending": "በሂደት ላይ",
        "submitted": "ቀርቧል",
        "inspection": "በፍተሻ ላይ",
        "held": "ታግዷል",
        "cleared": "ተፈቅዷል",
        "released": "ተለቋል",
    },
}


def _humanize(value: Any) -> str:
    return str(value).replace("_", " ") if value is not None else ""


def _lookup(table: Dict[str, Dict[str, str]], lang: str, value: Any) -> str:
    if value is None or value == "":
        return ""
    key = getattr(value, "value", value)
    key = str(key)
    return table.get(lang, {}).get(key) or table.get(lang, {}).get(key.lower()) or table.get("en", {}).get(key) or _humanize(key)


def format_datetime(value: Any) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    if isinstance(value, datetime):
        if value.hour == 0 and value.minute == 0:
            return value.strftime("%d %b %Y")
        return value.strftime("%d %b %Y %H:%M")
    return str(value)


def format_amount(value: Any) -> str:
    if value is None or value == "":
        return ""
    try:
        return f"{Decimal(str(value)):,.2f}"
    except (InvalidOperation, ValueError):
        return str(value)


# ---------------------------------------------------------------------------
# Event templates
# ---------------------------------------------------------------------------
TEMPLATES: Dict[str, Dict[str, Dict[str, str]]] = {
    E.SHIP_STATUS_CHANGED: {
        "en": {
            "subject": "Shipment {{ ref }} is {{ status }}",
            "text": "Shipment {{ ref }} is now {{ status }}.{% if tracking_url %} Track: {{ tracking_url }}{% endif %}",
        },
        "am": {
            "subject": "ጭነት {{ ref }}: {{ status }}",
            "text": "ጭነት {{ ref }} አሁን {{ status }}።{% if tracking_url %} ይከታተሉ: {{ tracking_url }}{% endif %}",
        },
    },
    E.SHIP_MILESTONE: {
        "en": {
            "subject": "Shipment {{ ref }} reached {{ milestone }}",
            "text": "Shipment {{ ref }} reached {{ milestone }}.{% if eta %} ETA: {{ eta }}.{% endif %}{% if tracking_url %} {{ tracking_url }}{% endif %}",
        },
        "am": {
            "subject": "ጭነት {{ ref }}: {{ milestone }} ደርሷል",
            "text": "ጭነት {{ ref }} {{ milestone }} ደርሷል።{% if eta %} የሚደርስበት ግምት: {{ eta }}።{% endif %}{% if tracking_url %} {{ tracking_url }}{% endif %}",
        },
    },
    E.SHIP_LATE: {
        "en": {
            "subject": "Shipment {{ ref }} is running late",
            "text": "Shipment {{ ref }} is running late.{% if eta %} New ETA: {{ eta }}.{% endif %} We are following up.",
        },
        "am": {
            "subject": "ጭነት {{ ref }} ዘግይቷል",
            "text": "ጭነት {{ ref }} ዘግይቷል።{% if eta %} አዲሱ ግምት: {{ eta }}።{% endif %} እየተከታተልን ነው።",
        },
    },
    E.TRACKING_LINK: {
        "en": {
            "subject": "Track shipment {{ ref }}",
            "text": "Track shipment {{ ref }} ({{ origin }} to {{ destination }}) live: {{ tracking_url }}",
        },
        "am": {
            "subject": "የጭነት {{ ref }} መከታተያ ሊንክ",
            "text": "ጭነት {{ ref }} ({{ origin }} - {{ destination }}) በቀጥታ ለመከታተል: {{ tracking_url }}",
        },
    },
    E.LOAD_OFFERED: {
        "en": {
            "subject": "New load: {{ origin }} to {{ destination }}",
            "text": "New load: {{ origin }} to {{ destination }}{% if container_count %}, {{ container_count }} container(s){% endif %}{% if amount %}, {{ amount }} {{ currency }}{% endif %}. Respond in the app{% if expires_at %} by {{ expires_at }}{% endif %}.",
        },
        "am": {
            "subject": "አዲስ ጭነት: {{ origin }} - {{ destination }}",
            "text": "አዲስ ጭነት: ከ{{ origin }} ወደ {{ destination }}{% if container_count %}፣ {{ container_count }} ኮንቴይነር{% endif %}{% if amount %}፣ {{ amount }} {{ currency }}{% endif %}።{% if expires_at %} እስከ {{ expires_at }} ድረስ{% endif %} በመተግበሪያው ምላሽ ይስጡ።",
        },
    },
    E.LOAD_OFFER_ACCEPTED: {
        "en": {
            "subject": "Your offer was accepted",
            "text": "Your offer{% if origin %} for {{ origin }} to {{ destination }}{% endif %}{% if ref %} ({{ ref }}){% endif %} was accepted. Please check the app for next steps.",
        },
        "am": {
            "subject": "ቅናሽዎ ተቀባይነት አግኝቷል",
            "text": "{% if origin %}ከ{{ origin }} ወደ {{ destination }} {% endif %}ያቀረቡት ቅናሽ{% if ref %} ({{ ref }}){% endif %} ተቀባይነት አግኝቷል። ቀጣይ ደረጃዎችን በመተግበሪያው ይመልከቱ።",
        },
    },
    E.PAYOUT_SENT: {
        "en": {
            "subject": "Payout sent: {{ amount }} {{ currency }}",
            "text": "Payout of {{ amount }} {{ currency }} has been sent{% if ref %} for {{ ref }}{% endif %}.{% if payment_reference %} Ref: {{ payment_reference }}{% endif %}",
        },
        "am": {
            "subject": "ክፍያ ተልኳል: {{ amount }} {{ currency }}",
            "text": "የ{{ amount }} {{ currency }} ክፍያ ተልኳል{% if ref %} ({{ ref }}){% endif %}።{% if payment_reference %} ማጣቀሻ: {{ payment_reference }}{% endif %}",
        },
    },
    E.FUEL_ADVANCE_APPROVED: {
        "en": {
            "subject": "Fuel advance approved",
            "text": "Fuel advance of {{ amount }} {{ currency }} approved{% if ref %} for {{ ref }}{% endif %}{% if plate_number %}, truck {{ plate_number }}{% endif %}.",
        },
        "am": {
            "subject": "የነዳጅ ቅድመ ክፍያ ጸድቋል",
            "text": "የ{{ amount }} {{ currency }} የነዳጅ ቅድመ ክፍያ ጸድቋል{% if ref %} ({{ ref }}){% endif %}{% if plate_number %}፣ ተሽከርካሪ {{ plate_number }}{% endif %}።",
        },
    },
    E.ROUTE_DEVIATION: {
        "en": {
            "subject": "Alert: truck {{ plate_number }} off route",
            "text": "Alert: truck {{ plate_number }}{% if ref %} ({{ ref }}){% endif %} left the planned route{% if location %} near {{ location }}{% endif %}.",
        },
        "am": {
            "subject": "ማስጠንቀቂያ: ተሽከርካሪ {{ plate_number }} ከመንገድ ወጥቷል",
            "text": "ማስጠንቀቂያ: ተሽከርካሪ {{ plate_number }}{% if ref %} ({{ ref }}){% endif %} ከታቀደው መንገድ ወጥቷል{% if location %}፣ {{ location }} አካባቢ{% endif %}።",
        },
    },
    E.UNUSUAL_STOP: {
        "en": {
            "subject": "Alert: truck {{ plate_number }} stopped",
            "text": "Alert: truck {{ plate_number }}{% if ref %} ({{ ref }}){% endif %} has stopped{% if minutes %} for {{ minutes }} min{% endif %}{% if location %} near {{ location }}{% endif %}.",
        },
        "am": {
            "subject": "ማስጠንቀቂያ: ተሽከርካሪ {{ plate_number }} ቆሟል",
            "text": "ማስጠንቀቂያ: ተሽከርካሪ {{ plate_number }}{% if ref %} ({{ ref }}){% endif %}{% if minutes %} ለ{{ minutes }} ደቂቃ{% endif %} ቆሟል{% if location %}፣ {{ location }} አካባቢ{% endif %}።",
        },
    },
    E.COMPLIANCE_EXPIRING: {
        "en": {
            "subject": "Reminder: {{ document }} expires {{ expires_at }}",
            "text": "Reminder: {{ document }}{% if subject_name %} for {{ subject_name }}{% endif %} expires on {{ expires_at }}. Please renew and upload it.",
        },
        "am": {
            "subject": "ማስታወሻ: {{ document }} ጊዜው ያበቃል",
            "text": "ማስታወሻ: {% if subject_name %}የ{{ subject_name }} {% endif %}{{ document }} በ{{ expires_at }} ጊዜው ያበቃል። እባክዎ አድሰው ይጫኑ።",
        },
    },
    E.DEMURRAGE_WARNING: {
        "en": {
            "subject": "Container {{ container_number }}: free time ending",
            "text": "Container {{ container_number }}: free time ends {{ deadline }}.{% if daily_charge %} Then {{ daily_charge }} {{ currency }}/day.{% endif %} Please return it on time.",
        },
        "am": {
            "subject": "ኮንቴይነር {{ container_number }}: የነጻ ጊዜ ሊያበቃ ነው",
            "text": "ኮንቴይነር {{ container_number }}: የነጻ ጊዜው በ{{ deadline }} ያበቃል።{% if daily_charge %} ከዚያ በቀን {{ daily_charge }} {{ currency }} ይከፈላል።{% endif %} እባክዎ በጊዜ ይመልሱ።",
        },
    },
    E.CUSTOMS_STATUS_CHANGED: {
        "en": {
            "subject": "Shipment {{ ref }} customs: {{ customs_status }}",
            "text": "Shipment {{ ref }} customs: {{ customs_status }}{% if location %} at {{ location }}{% endif %}.{% if note %} {{ note }}{% endif %}",
        },
        "am": {
            "subject": "ጭነት {{ ref }} ጉምሩክ: {{ customs_status }}",
            "text": "የጭነት {{ ref }} የጉምሩክ ሁኔታ: {{ customs_status }}{% if location %} ({{ location }}){% endif %}።{% if note %} {{ note }}{% endif %}",
        },
    },
    E.INVOICE_ISSUED: {
        "en": {
            "subject": "Invoice {{ invoice_number }} issued",
            "text": "Invoice{% if invoice_number %} {{ invoice_number }}{% endif %}{% if amount %} for {{ amount }} {{ currency }}{% endif %} has been issued{% if ref %} ({{ ref }}){% endif %}.{% if due_date %} Due: {{ due_date }}.{% endif %}",
        },
        "am": {
            "subject": "ደረሰኝ {{ invoice_number }} ወጥቷል",
            "text": "{% if amount %}የ{{ amount }} {{ currency }} {% endif %}ደረሰኝ{% if invoice_number %} {{ invoice_number }}{% endif %} ወጥቷል{% if ref %} ({{ ref }}){% endif %}።{% if due_date %} የመክፈያ ቀን: {{ due_date }}።{% endif %}",
        },
    },
    E.INVOICE_OVERDUE: {
        "en": {
            "subject": "Invoice {{ invoice_number }} is overdue",
            "text": "Invoice{% if invoice_number %} {{ invoice_number }}{% endif %}{% if amount %} ({{ amount }} {{ currency }}){% endif %} is overdue{% if due_date %} since {{ due_date }}{% endif %}{% if ref %}, shipment {{ ref }}{% endif %}. Please pay as soon as possible.",
        },
        "am": {
            "subject": "ደረሰኝ {{ invoice_number }} የመክፈያ ጊዜው አልፏል",
            "text": "የደረሰኝ{% if invoice_number %} {{ invoice_number }}{% endif %}{% if amount %} ({{ amount }} {{ currency }}){% endif %} የመክፈያ ጊዜ{% if due_date %} ከ{{ due_date }} ጀምሮ{% endif %} አልፏል{% if ref %}፣ ጭነት {{ ref }}{% endif %}። እባክዎ በተቻለ ፍጥነት ይክፈሉ።",
        },
    },
    E.PAYOUT_SLA_BREACHED: {
        "en": {
            "subject": "Payout overdue{% if transporter_name %}: {{ transporter_name }}{% endif %}",
            "text": "Payout overdue{% if hours_overdue %} by {{ hours_overdue }} h{% endif %}{% if transporter_name %} for {{ transporter_name }}{% endif %}{% if ship_item_id %}, ship item {{ ship_item_id }}{% endif %}{% if ref %} ({{ ref }}){% endif %}. Please process it.",
        },
        "am": {
            "subject": "ክፍያ ዘግይቷል{% if transporter_name %}: {{ transporter_name }}{% endif %}",
            "text": "{% if transporter_name %}ለ{{ transporter_name }} {% endif %}የሚከፈለው ክፍያ{% if hours_overdue %} በ{{ hours_overdue }} ሰዓት{% endif %} ዘግይቷል{% if ship_item_id %}፣ የጭነት ንጥል {{ ship_item_id }}{% endif %}{% if ref %} ({{ ref }}){% endif %}። እባክዎ ያስፈጽሙ።",
        },
    },
    E.GPS_OFFLINE: {
        "en": {
            "subject": "Alert: no GPS from {% if plate_number %}truck {{ plate_number }}{% else %}a truck{% endif %}",
            "text": "Alert: no GPS signal from {% if plate_number %}truck {{ plate_number }}{% else %}truck #{{ truck_id }}{% endif %}{% if ref %} ({{ ref }}){% endif %}{% if never_reported %} since the trip started{% elif minutes %} for {{ minutes }} min{% endif %}. Please check the device and call the driver.",
        },
        "am": {
            "subject": "ማስጠንቀቂያ: {% if plate_number %}ከተሽከርካሪ {{ plate_number }}{% else %}ከተሽከርካሪ{% endif %} የጂፒኤስ መረጃ የለም",
            "text": "ማስጠንቀቂያ: {% if plate_number %}ከተሽከርካሪ {{ plate_number }}{% else %}ከተሽከርካሪ #{{ truck_id }}{% endif %}{% if ref %} ({{ ref }}){% endif %}{% if never_reported %} ጉዞው ከተጀመረ ጀምሮ{% elif minutes %} ለ{{ minutes }} ደቂቃ{% endif %} የጂፒኤስ መረጃ አልደረሰም። እባክዎ መሣሪያውን ያረጋግጡ እና ሹፌሩን ይደውሉ።",
        },
    },
    E.INCIDENT_REPORTED: {
        "en": {
            "subject": "Incident reported{% if ref %} on shipment {{ ref }}{% endif %}",
            "text": "Incident reported{% if ref %} on shipment {{ ref }}{% endif %}{% if incident_type %}: {{ incident_type }}{% endif %}{% if severity %} ({{ severity }}){% endif %}{% if location_description %} near {{ location_description }}{% endif %}.{% if title %} {{ title }}{% endif %}",
        },
        "am": {
            "subject": "ችግር ተመዝግቧል{% if ref %}: ጭነት {{ ref }}{% endif %}",
            "text": "{% if ref %}በጭነት {{ ref }} ላይ {% endif %}ችግር ተመዝግቧል{% if incident_type %}: {{ incident_type }}{% endif %}{% if severity %} ({{ severity }}){% endif %}{% if location_description %}፣ {{ location_description }} አካባቢ{% endif %}።{% if title %} {{ title }}{% endif %}",
        },
    },
    E.INCIDENT_UPDATED: {
        "en": {
            "subject": "Incident update{% if ref %}: shipment {{ ref }}{% endif %}",
            "text": "Incident{% if incident_id %} #{{ incident_id }}{% endif %}{% if ref %} on shipment {{ ref }}{% endif %} is now {{ incident_status or 'updated' }}.{% if resolution_note %} {{ resolution_note }}{% endif %}",
        },
        "am": {
            "subject": "የችግር ሪፖርት ማሻሻያ{% if ref %}: ጭነት {{ ref }}{% endif %}",
            "text": "{% if ref %}በጭነት {{ ref }} ላይ ያለው {% endif %}ችግር{% if incident_id %} #{{ incident_id }}{% endif %} ሁኔታ: {{ incident_status or 'ተሻሽሏል' }}።{% if resolution_note %} {{ resolution_note }}{% endif %}",
        },
    },
    E.CLAIM_SUBMITTED: {
        "en": {
            "subject": "Claim {{ claim_number or '' }} submitted",
            "text": "Claim{% if claim_number %} {{ claim_number }}{% endif %}{% if ref %} for shipment {{ ref }}{% endif %} was submitted{% if claimed_amount %} for {{ claimed_amount }} {{ currency }}{% endif %}. We will review it.",
        },
        "am": {
            "subject": "የካሳ ጥያቄ {{ claim_number or '' }} ቀርቧል",
            "text": "{% if ref %}ለጭነት {{ ref }} {% endif %}የካሳ ጥያቄ{% if claim_number %} {{ claim_number }}{% endif %}{% if claimed_amount %} ({{ claimed_amount }} {{ currency }}){% endif %} ቀርቧል። እንገመግመዋለን።",
        },
    },
    E.CLAIM_DECIDED: {
        "en": {
            "subject": "Claim {{ claim_number or '' }}: {{ decision or claim_status or 'decided' }}",
            "text": "Claim{% if claim_number %} {{ claim_number }}{% endif %}{% if ref %} (shipment {{ ref }}){% endif %}: {{ decision or claim_status or 'decided' }}{% if approved_amount %}, approved {{ approved_amount }} {{ currency }}{% endif %}{% if deduction_amount %}, deduction {{ deduction_amount }} {{ currency }}{% endif %}.{% if decision_note %} {{ decision_note }}{% endif %}",
        },
        "am": {
            "subject": "የካሳ ጥያቄ {{ claim_number or '' }}: ውሳኔ ተሰጥቷል",
            "text": "የካሳ ጥያቄ{% if claim_number %} {{ claim_number }}{% endif %}{% if ref %} (ጭነት {{ ref }}){% endif %}: {{ decision or claim_status or 'ውሳኔ ተሰጥቷል' }}{% if approved_amount %}፣ የጸደቀ {{ approved_amount }} {{ currency }}{% endif %}{% if deduction_amount %}፣ ተቀናሽ {{ deduction_amount }} {{ currency }}{% endif %}።{% if decision_note %} {{ decision_note }}{% endif %}",
        },
    },
    E.CLAIM_SETTLED: {
        "en": {
            "subject": "Claim {{ claim_number or '' }} settled",
            "text": "Claim{% if claim_number %} {{ claim_number }}{% endif %}{% if ref %} (shipment {{ ref }}){% endif %} has been settled{% if approved_amount %}: {{ approved_amount }} {{ currency }}{% endif %}.{% if settlement_reference %} Ref: {{ settlement_reference }}{% endif %}",
        },
        "am": {
            "subject": "የካሳ ጥያቄ {{ claim_number or '' }} ተከፍሏል",
            "text": "የካሳ ጥያቄ{% if claim_number %} {{ claim_number }}{% endif %}{% if ref %} (ጭነት {{ ref }}){% endif %} ተጠናቋል{% if approved_amount %}: {{ approved_amount }} {{ currency }}{% endif %}።{% if settlement_reference %} ማጣቀሻ: {{ settlement_reference }}{% endif %}",
        },
    },
    E.DRIVER_LOGIN_CODE: {
        "en": {
            "subject": "Your login code",
            "text": "{% if driver_name %}{{ driver_name }}, y{% else %}Y{% endif %}our driver app login code is {{ code }}.{% if validity_minutes or expires_minutes %} It expires in {{ validity_minutes or expires_minutes }} minutes.{% endif %} Do not share it.",
        },
        "am": {
            "subject": "የመግቢያ ኮድ",
            "text": "{% if driver_name %}{{ driver_name }}፣ {% endif %}የሹፌር መተግበሪያ መግቢያ ኮድዎ {{ code }} ነው።{% if validity_minutes or expires_minutes %} በ{{ validity_minutes or expires_minutes }} ደቂቃ ውስጥ ጊዜው ያልፋል።{% endif %} ለማንም አያጋሩ።",
        },
    },
    E.PHONE_VERIFICATION_CODE: {
        "en": {
            "subject": "Your verification code",
            "text": "Your verification code is {{ code }}.{% if expires_minutes %} It expires in {{ expires_minutes }} minutes.{% endif %} Do not share it.",
        },
        "am": {
            "subject": "የማረጋገጫ ኮድ",
            "text": "የማረጋገጫ ኮድዎ {{ code }} ነው።{% if expires_minutes %} በ{{ expires_minutes }} ደቂቃ ውስጥ ጊዜው ያልፋል።{% endif %} ለማንም አያጋሩ።",
        },
    },
    E.DRIVER_APP_INVITE: {
        "en": {
            "subject": "Join {{ transporter_name or 'your transporter' }} on the driver app",
            "text": "Hello{% if driver_name %} {{ driver_name }}{% endif %}, {{ transporter_name or 'your transporter' }} invited you to the driver app.{% if app_url or app_link %} Get it here: {{ app_url or app_link }}{% endif %}",
        },
        "am": {
            "subject": "የሹፌር መተግበሪያ ግብዣ",
            "text": "ሰላም{% if driver_name %} {{ driver_name }}{% endif %}፣ {{ transporter_name or 'ትራንስፖርተርዎ' }} ወደ ሹፌር መተግበሪያ ጋብዞዎታል።{% if app_url or app_link %} እዚህ ያግኙት: {{ app_url or app_link }}{% endif %}",
        },
    },
    E.ONBOARDING_APPROVED: {
        "en": {
            "subject": "Your account is approved",
            "text": "{% if organization_name %}{{ organization_name }}: y{% else %}Y{% endif %}our account has been approved. You can now use the platform.{% if login_url %} Log in: {{ login_url }}{% endif %}",
        },
        "am": {
            "subject": "መለያዎ ጸድቋል",
            "text": "{% if organization_name %}{{ organization_name }}: {% endif %}መለያዎ ጸድቋል። አሁን መድረኩን መጠቀም ይችላሉ።{% if login_url %} ይግቡ: {{ login_url }}{% endif %}",
        },
    },
    E.ONBOARDING_REJECTED: {
        "en": {
            "subject": "Your account application was not approved",
            "text": "{% if organization_name %}{{ organization_name }}: y{% else %}Y{% endif %}our account application was not approved.{% if reason %} Reason: {{ reason }}{% endif %}",
        },
        "am": {
            "subject": "የመለያ ማመልከቻዎ አልጸደቀም",
            "text": "{% if organization_name %}{{ organization_name }}: {% endif %}የመለያ ማመልከቻዎ አልጸደቀም።{% if reason %} ምክንያት: {{ reason }}{% endif %}",
        },
    },
    E.ONBOARDING_CHANGES_REQUESTED: {
        "en": {
            "subject": "Action needed on your account application",
            "text": "{% if organization_name %}{{ organization_name }}: p{% else %}P{% endif %}lease update your account application.{% if reason %} {{ reason }}{% endif %}{% if login_url %} {{ login_url }}{% endif %}",
        },
        "am": {
            "subject": "በመለያ ማመልከቻዎ ላይ ማስተካከያ ያስፈልጋል",
            "text": "{% if organization_name %}{{ organization_name }}: {% endif %}እባክዎ የመለያ ማመልከቻዎን ያስተካክሉ።{% if reason %} {{ reason }}{% endif %}{% if login_url %} {{ login_url }}{% endif %}",
        },
    },
    E.POP_UPLOADED: {
        "en": {
            "subject": "Proof of payment uploaded for shipment {{ ref }}",
            "text": "{{ shipper_name or 'The shipper' }} uploaded proof of payment for shipment {{ ref }}{% if item_count and item_count > 1 %} ({{ item_count }} items){% elif ship_item_id %} (item #{{ ship_item_id }}){% endif %}. Please review it.",
        },
        "am": {
            "subject": "ለጭነት {{ ref }} የክፍያ ማረጋገጫ ተሰቅሏል",
            "text": "{{ shipper_name or 'ላኪው' }} ለጭነት {{ ref }}{% if item_count and item_count > 1 %} ({{ item_count }} ዕቃዎች){% elif ship_item_id %} (ዕቃ #{{ ship_item_id }}){% endif %} የክፍያ ማረጋገጫ ሰቅሏል። እባክዎ ይገምግሙ።",
        },
    },
    E.POP_REVIEWED: {
        "en": {
            "subject": "Proof of payment {% if approved %}approved{% else %}rejected{% endif %}: shipment {{ ref }}",
            "text": "Your proof of payment for shipment {{ ref }}{% if ship_item_id %} (item #{{ ship_item_id }}){% endif %} was {% if approved %}approved{% else %}rejected{% endif %}{% if transporter_name %} by {{ transporter_name }}{% endif %}.{% if not approved %}{% if reason %} Reason: {{ reason }}.{% endif %} Please upload a new one.{% endif %}",
        },
        "am": {
            "subject": "የክፍያ ማረጋገጫ {% if approved %}ጸድቋል{% else %}ውድቅ ተደርጓል{% endif %}: ጭነት {{ ref }}",
            "text": "ለጭነት {{ ref }}{% if ship_item_id %} (ዕቃ #{{ ship_item_id }}){% endif %} ያቀረቡት የክፍያ ማረጋገጫ{% if transporter_name %} በ{{ transporter_name }}{% endif %} {% if approved %}ጸድቋል።{% else %}ውድቅ ተደርጓል።{% if reason %} ምክንያት: {{ reason }}።{% endif %} እባክዎ አዲስ ይስቀሉ።{% endif %}",
        },
    },
    E.VERIFICATION_FAILED_CHECKS: {
        "en": {
            "subject": "Please fix your {{ document }}{% if ref %} (shipment {{ ref }}){% endif %}",
            "text": "Your {{ document }}{% if ref %} for shipment {{ ref }}{% endif %} has {{ failed_count }} problem(s){% if first_problem %}: {{ first_problem }}{% endif %}. Please correct it and upload again.",
        },
        "am": {
            "subject": "እባክዎ {{ document }}ዎን ያስተካክሉ{% if ref %} (ጭነት {{ ref }}){% endif %}",
            "text": "{% if ref %}ለጭነት {{ ref }} {% endif %}የሰቀሉት {{ document }} {{ failed_count }} ችግር(ዎች) አሉት{% if first_problem %}: {{ first_problem }}{% endif %}። እባክዎ አስተካክለው እንደገና ይስቀሉ።",
        },
    },
    E.VERIFICATION_DECIDED: {
        "en": {
            "subject": "{{ document|capitalize }} {% if approved %}approved{% else %}rejected{% endif %}{% if ref %}: shipment {{ ref }}{% endif %}",
            "text": "Your {{ document }}{% if ref %} for shipment {{ ref }}{% endif %} was {% if approved %}approved{% else %}rejected{% endif %}.{% if not approved %}{% if reason %} Reason: {{ reason }}.{% endif %}{% if note %} {{ note }}{% endif %} Please upload a new one.{% endif %}",
        },
        "am": {
            "subject": "{{ document }} {% if approved %}ጸድቋል{% else %}ውድቅ ተደርጓል{% endif %}{% if ref %}: ጭነት {{ ref }}{% endif %}",
            "text": "{% if ref %}ለጭነት {{ ref }} {% endif %}ያቀረቡት {{ document }} {% if approved %}ጸድቋል።{% else %}ውድቅ ተደርጓል።{% if reason %} ምክንያት: {{ reason }}።{% endif %}{% if note %} {{ note }}{% endif %} እባክዎ አዲስ ይስቀሉ።{% endif %}",
        },
    },
}

# Events that bypass quiet hours (safety)
URGENT_EVENTS = {E.ROUTE_DEVIATION, E.UNUSUAL_STOP, E.DRIVER_LOGIN_CODE, E.PHONE_VERIFICATION_CODE}

# One-time codes: never deferred (urgent), never deduplicated against an earlier send (a resend
# must go out; SQS redelivery of the same message is still recognised), and their text is
# masked in console-provider logs. NotificationLog never stores message context.
SECRET_CODE_EVENTS = {E.DRIVER_LOGIN_CODE, E.PHONE_VERIFICATION_CODE}
NO_DEDUPE_EVENTS = set(SECRET_CODE_EVENTS)

# ---------------------------------------------------------------------------
# Telegram bot texts
# ---------------------------------------------------------------------------
BOT_TEXTS: Dict[str, Dict[str, str]] = {
    "help": {
        "en": (
            "Commands:\n"
            "/track <tracking number> - shipment status\n"
            "/language am|en - change language\n"
            "/pod <ship item id> - write this as the caption of a photo to send proof of delivery\n"
            "/stop - stop Telegram notifications\n"
            "/help - show this message"
        ),
        "am": (
            "ትዕዛዞች:\n"
            "/track <የመከታተያ ቁጥር> - የጭነት ሁኔታ\n"
            "/language am|en - ቋንቋ ለመቀየር\n"
            "/pod <የጭነት ንጥል ቁጥር> - የማስረከቢያ ማረጋገጫ (POD) ፎቶ ሲልኩ ይህን በፎቶው መግለጫ ላይ ይጻፉ\n"
            "/stop - የቴሌግራም መልዕክቶችን ለማቆም\n"
            "/help - ይህን መልዕክት ለማየት"
        ),
    },
    "welcome_linked": {
        "en": "Your Telegram is now linked{% if name %}, {{ name }}{% endif %}. You will receive notifications here. Send /help for commands.",
        "am": "ቴሌግራምዎ ተገናኝቷል{% if name %}፣ {{ name }}{% endif %}። መልዕክቶች እዚህ ይደርስዎታል። ለትዕዛዞች /help ይላኩ።",
    },
    "welcome_unlinked": {
        "en": "Welcome! To receive notifications, open the Telegram link from your account page. Send /help for commands.",
        "am": "እንኳን ደህና መጡ! መልዕክቶችን ለመቀበል ከመለያዎ ገጽ ያለውን የቴሌግራም ሊንክ ይክፈቱ። ለትዕዛዞች /help ይላኩ።",
    },
    "link_invalid": {
        "en": "This link code is invalid or has expired. Please generate a new one.",
        "am": "ይህ የማገናኛ ኮድ ትክክል አይደለም ወይም ጊዜው አልፎበታል። እባክዎ አዲስ ኮድ ይፍጠሩ።",
    },
    "not_linked": {
        "en": "Your Telegram is not linked to an account yet. Open the link from your account page first.",
        "am": "ቴሌግራምዎ ገና ከመለያ ጋር አልተገናኘም። መጀመሪያ ከመለያዎ ገጽ ያለውን ሊንክ ይክፈቱ።",
    },
    "track_usage": {
        "en": "Usage: /track <tracking number>",
        "am": "አጠቃቀም: /track <የመከታተያ ቁጥር>",
    },
    "track_not_found": {
        "en": "No shipment was found with that tracking number.",
        "am": "በዚህ የመከታተያ ቁጥር የተመዘገበ ጭነት አልተገኘም።",
    },
    "track_result": {
        "en": (
            "Shipment {{ ref }}\nStatus: {{ status }}\nRoute: {{ origin }} -> {{ destination }}"
            "{% if milestone %}\nLatest: {{ milestone }}{% if milestone_at %} ({{ milestone_at }}){% endif %}{% endif %}"
            "{% if eta %}\nETA: {{ eta }}{% endif %}"
            "{% if tracking_url %}\nLive map: {{ tracking_url }}{% endif %}"
        ),
        "am": (
            "ጭነት {{ ref }}\nሁኔታ: {{ status }}\nመስመር: {{ origin }} -> {{ destination }}"
            "{% if milestone %}\nየቅርብ ጊዜ ቦታ: {{ milestone }}{% if milestone_at %} ({{ milestone_at }}){% endif %}{% endif %}"
            "{% if eta %}\nየሚደርስበት ግምት: {{ eta }}{% endif %}"
            "{% if tracking_url %}\nበካርታ ይከታተሉ: {{ tracking_url }}{% endif %}"
        ),
    },
    "language_set": {
        "en": "Language set to English.",
        "am": "ቋንቋ ወደ አማርኛ ተቀይሯል።",
    },
    "language_usage": {
        "en": "Usage: /language am  or  /language en",
        "am": "አጠቃቀም: /language am  ወይም  /language en",
    },
    "pod_usage": {
        "en": "To send a proof of delivery, send a photo with the caption: /pod <ship item id>",
        "am": "የማስረከቢያ ማረጋገጫ ለመላክ ፎቶውን ከዚህ መግለጫ ጋር ይላኩ: /pod <የጭነት ንጥል ቁጥር>",
    },
    "pod_not_allowed": {
        "en": "You are not assigned to ship item {{ ship_item_id }}, or it is not on the road yet.",
        "am": "ለጭነት ንጥል {{ ship_item_id }} አልተመደቡም፣ ወይም ጉዞው ገና አልተጀመረም።",
    },
    "pod_received": {
        "en": "Photo received for ship item {{ ship_item_id }}. It will be reviewed before it is accepted as proof of delivery.",
        "am": "ለጭነት ንጥል {{ ship_item_id }} ፎቶው ደርሷል። እንደ ማስረከቢያ ማረጋገጫ ከመቀበሉ በፊት ይገመገማል።",
    },
    "stopped": {
        "en": "Telegram notifications are stopped. Use a new link code to turn them on again.",
        "am": "የቴሌግራም መልዕክቶች ቆመዋል። እንደገና ለመጀመር አዲስ የማገናኛ ኮድ ይጠቀሙ።",
    },
    "phone_otp": {
        "en": "Your verification code is {{ code }}. It expires in {{ minutes }} minutes. Do not share it.",
        "am": "የማረጋገጫ ኮድዎ {{ code }} ነው። በ{{ minutes }} ደቂቃ ውስጥ ጊዜው ያልፋል። ለማንም አያጋሩ።",
    },
    "unknown": {
        "en": "Sorry, I did not understand that. Send /help for commands.",
        "am": "ይቅርታ፣ አልገባኝም። ለትዕዛዞች /help ይላኩ።",
    },
}

# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
_env = SandboxedEnvironment(autoescape=False, undefined=ChainableUndefined, trim_blocks=True, lstrip_blocks=True)


@dataclass
class RenderedMessage:
    subject: str
    text: str
    telegram_text: str


def normalize_language(lang: Optional[str], default: str = "en") -> str:
    lang = (getattr(lang, "value", lang) or default or "en").lower()
    return lang if lang in SUPPORTED_LANGUAGES else "en"


def short_ref(context: Dict[str, Any]) -> str:
    if context.get("reference"):
        return str(context["reference"])
    tn = context.get("tracking_number")
    if tn:
        return str(tn)[:8]
    if context.get("ship_id"):
        return f"#{context['ship_id']}"
    return ""


def build_render_context(context: Dict[str, Any], lang: str) -> Dict[str, Any]:
    """Translate / format well-known context keys for the given language."""
    ctx = dict(context or {})
    ctx["ref"] = short_ref(ctx)
    # Incident / claim publishers send their own "status" (not a ship status)
    if ctx.get("incident_id") is not None and ctx.get("status"):
        ctx.setdefault("incident_status", _humanize(ctx["status"]))
    if ctx.get("claim_id") is not None and ctx.get("status"):
        ctx.setdefault("claim_status", _humanize(ctx["status"]))
    for key in ("incident_type", "severity", "decision", "claim_type", "against_party"):
        if ctx.get(key):
            ctx[key] = _humanize(getattr(ctx[key], "value", ctx[key]))
    for key in ("claimed_amount", "approved_amount", "deduction_amount"):
        if ctx.get(key) not in (None, ""):
            ctx[key] = format_amount(ctx[key])
    status_value = ctx.get("new_status") or ctx.get("status")
    ctx["status"] = _lookup(STATUS_LABELS, lang, status_value) if status_value else ""
    for key in ("origin", "destination", "location"):
        if ctx.get(key) and lang == "am":
            ctx[key] = LOCATION_LABELS_AM.get(str(ctx[key]), str(ctx[key]))
        elif ctx.get(key):
            ctx[key] = _humanize(ctx[key]) if str(ctx[key]).islower() else str(ctx[key])
    if ctx.get("milestone"):
        ctx["milestone"] = _lookup(MILESTONE_LABELS, lang, ctx["milestone"])
    if ctx.get("document") or ctx.get("document_type"):
        ctx["document"] = _lookup(DOCUMENT_LABELS, lang, ctx.get("document") or ctx.get("document_type"))
    if ctx.get("customs_status"):
        ctx["customs_status"] = _lookup(CUSTOMS_LABELS, lang, ctx["customs_status"])
    # Aliases used by other publishers
    if ctx.get("amount") in (None, ""):
        for alt in ("offered_price", "price", "total"):
            if ctx.get(alt) not in (None, ""):
                ctx["amount"] = ctx[alt]
                break
    if not ctx.get("ship_item_id") and ctx.get("payable_ship_item_id"):
        ctx["ship_item_id"] = ctx["payable_ship_item_id"]
    for key in ("eta", "expires_at", "deadline", "milestone_at", "due_date"):
        if ctx.get(key):
            ctx[key] = format_datetime(ctx[key])
    for key in ("amount", "daily_charge"):
        if ctx.get(key) not in (None, ""):
            ctx[key] = format_amount(ctx[key])
    ctx.setdefault("currency", "ETB")
    return ctx


def render_string(template: str, ctx: Dict[str, Any]) -> str:
    out = _env.from_string(template).render(**ctx)
    return " ".join(out.split(" ")).strip()  # trim edges, keep newlines


def has_template(event: str) -> bool:
    return event in TEMPLATES


def render_notification(event: str, lang: str, context: Dict[str, Any]) -> RenderedMessage:
    lang = normalize_language(lang)
    spec = TEMPLATES.get(event)
    if not spec:
        raise KeyError(f"No notification template for event {event!r}")
    tpl = spec.get(lang) or spec["en"]
    ctx = build_render_context(context, lang)
    text = render_string(tpl["text"], ctx)
    return RenderedMessage(
        subject=render_string(tpl.get("subject", event), ctx),
        text=text,
        telegram_text=render_string(tpl["telegram"], ctx) if tpl.get("telegram") else text,
    )


def bot_text(key: str, lang: str, **ctx: Any) -> str:
    lang = normalize_language(lang)
    spec = BOT_TEXTS[key]
    return render_string(spec.get(lang) or spec["en"], ctx)
