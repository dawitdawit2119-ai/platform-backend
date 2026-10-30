from __future__ import annotations

from enum import Enum


class GeofenceTypeEnum(Enum):
    PORT = "port"
    BORDER = "border"
    DRY_PORT = "dry_port"
    WAREHOUSE = "warehouse"
    CHECKPOINT = "checkpoint"
    CUSTOM = "custom"


class MilestoneTypeEnum(Enum):
    ENTERED = "entered"            # truck entered a geofence (GPS)
    EXITED = "exited"              # truck left a geofence (GPS)
    PICKED_UP = "picked_up"        # transporter marked the item picked up
    DELIVERED = "delivered"        # transporter marked the item delivered
    CUSTOMS_CLEARED = "customs_cleared"
    CUSTOMS_HOLD = "customs_hold"
    GATE_OUT = "gate_out"          # port gate-out (manual)
    MANUAL = "manual"              # any other CS note


class MilestoneSourceEnum(Enum):
    GPS = "gps"
    MANUAL = "manual"
    SYSTEM = "system"


class TruckAlertTypeEnum(Enum):
    ROUTE_DEVIATION = "route_deviation"
    UNUSUAL_STOP = "unusual_stop"   # stationary too long outside any geofence
    NIGHT_STOP = "night_stop"       # any stop outside geofences during night hours
    LATE = "late"                   # ETA beyond delivery_date + grace
    GPS_OFFLINE = "gps_offline"     # no GPS point for N minutes (or none since the trip started)


class AlertSeverityEnum(Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class EtaMethodEnum(Enum):
    HISTORICAL = "historical"       # median segment durations from past milestones (+ live speed for the current leg)
    RECENT_SPEED = "recent_speed"   # remaining distance / recent effective speed
    DEFAULT_SPEED = "default_speed" # remaining distance / configured corridor speed
