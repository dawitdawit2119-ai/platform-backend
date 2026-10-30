"""
Tracking / fleet-safety tuning: geofence milestones, ETA, route deviation, unusual stops,
driver scorecards.

All values can be overridden with environment variables (or .env) using the TRACKING_
prefix, e.g. TRACKING_DEVIATION_DISTANCE_KM=20, TRACKING_GPS_SPEED_UNIT=km_per_h.
"""
from __future__ import annotations

from typing import List, Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# Multiplier that converts the raw LocationLog.speed value to km/h
_SPEED_TO_KMH = {
    "m_per_h": 0.001,   # GPS51 open API documents `speed` in metres per hour
    "km_per_h": 1.0,
    "m_per_s": 3.6,
    "knots": 1.852,
}


class TrackingSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="TRACKING_",
        extra="ignore",
    )

    # --- Pipeline bounds (runs after every GPS poll) ---
    pipeline_enabled: bool = True
    max_points_per_truck_per_run: int = 500       # older backlog is processed on the next runs
    initial_lookback_minutes: int = 120           # first time a truck is seen: only look this far back

    # --- GPS units ---
    # The LocationLog.speed comment says m/s, but the GPS tracker stores GPS51's raw `speed`
    # unchanged, and GPS51's open API documents it in m/h. Verify against a real raw_payload
    # (compare speed with distance/time between two points) and override if needed.
    gps_speed_unit: Literal["m_per_h", "km_per_h", "m_per_s", "knots"] = "m_per_h"

    # --- Geofences / milestones ---
    geofence_exit_confirm_points: int = 2         # consecutive outside points before an exit is recorded
    milestone_notify_geofence_types: List[str] = ["port", "border", "dry_port", "warehouse"]

    # --- Corridor (ordered geofence codes, Djibouti -> Addis; reversed automatically for return trips) ---
    corridor_geofence_codes: List[str] = [
        "DJIBOUTI_PORT", "GRAND_BARA", "YOBOKI", "GALAFI", "SERDO", "SEMERA",
        "MILLE", "GEWANE", "AWASH", "ADAMA", "MODJO_DRY_PORT", "KALITY",
    ]
    road_winding_factor: float = 1.15             # road km / straight-line km along the corridor
    off_corridor_winding_factor: float = 1.3      # when origin/destination is off the corridor

    # --- Route deviation ---
    deviation_distance_km: float = 15.0
    deviation_consecutive_points: int = 3

    # --- Stops ---
    stationary_speed_kmh: float = 3.0
    stationary_drift_m: float = 250.0             # moved further than this from the stop anchor = moving
    unusual_stop_minutes: int = 60                # outside any geofence
    night_stop_min_minutes: int = 10              # "any stop" at night = stationary at least this long
    night_start_hour: int = 22
    night_end_hour: int = 5
    local_timezone: str = "Africa/Addis_Ababa"
    local_utc_offset_hours: int = 3               # fallback when tz database is unavailable (no DST in ET)

    # --- Alerts ---
    alert_debounce_minutes: int = 360             # max one alert per type per ship item per window

    # --- GPS offline (no point for N minutes, or none since the pipeline first saw the trip) ---
    gps_offline_enabled: bool = True
    gps_offline_minutes: int = 60
    gps_offline_high_minutes: int = 360           # offline this long when raised -> HIGH severity
    # When at least this many active trucks are ALL offline, assume the GPS provider / our poller is
    # down and raise nothing (logged instead). 0 disables the guard.
    gps_offline_outage_min_trucks: int = 5

    # --- ETA ---
    default_corridor_speed_kmh: float = 40.0
    eta_recent_points: int = 30
    eta_recent_window_minutes: int = 180
    eta_min_effective_speed_kmh: float = 8.0
    eta_max_effective_speed_kmh: float = 80.0
    eta_history_days: int = 120
    eta_min_history_samples: int = 2
    late_grace_hours: float = 6.0

    # --- Driver scorecard ---
    speed_limit_kmh: float = 80.0
    harsh_brake_kmh_per_s: float = 10.0           # ~0.28 g
    harsh_accel_kmh_per_s: float = 8.0
    harsh_max_gap_seconds: int = 30               # ignore deltas across larger gaps (GPS poll interval)
    max_plausible_speed_kmh: float = 160.0        # drop GPS jumps implying more than this
    long_stop_minutes: int = 60
    on_time_grace_hours: float = 0.0
    score_penalty_speeding: float = 2.0
    score_cap_speeding: float = 30.0
    score_penalty_harsh: float = 1.0
    score_cap_harsh: float = 20.0
    score_penalty_long_stop: float = 3.0
    score_cap_long_stop: float = 15.0
    score_penalty_night_stop: float = 5.0
    score_cap_night_stop: float = 15.0
    score_penalty_deviation: float = 5.0
    score_cap_deviation: float = 15.0
    score_penalty_late_per_hour: float = 1.0
    score_cap_late: float = 25.0
    backfill_batch_size: int = 200

    @property
    def speed_to_kmh(self) -> float:
        return _SPEED_TO_KMH[self.gps_speed_unit]


tracking_settings = TrackingSettings()
