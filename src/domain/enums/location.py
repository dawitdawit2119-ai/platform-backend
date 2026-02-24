from __future__ import annotations
from enum import Enum

class LocationEnum(Enum):
    ADDIS_ABABA = "Addis Ababa"
    ADAMA = "Adama"
    DUKEM = "Dukem"
    BISHOFTU = "Bishoftu"
    HAWASSA = "Hawassa"
    SHASHEMENE = "Shashemene"
    DJIBOUTI = "Djibouti"
    DEBRE_ZEIT="debre_zeit"
    DJIBOUTI_PORT = "Djibouti Port"





class TrajectoryResolution(str, Enum):
    LOW = "low"
    MID = "mid"
    HIGH = "high"

RESOLUTION_MIDDLE_POINTS = {
    TrajectoryResolution.LOW: 50,
    TrajectoryResolution.MID: 100,
    TrajectoryResolution.HIGH: 200, 
}


class TrajectoryFilterTypeEnum(str, Enum):
    TIME = "time"
    DISTANCE = "distance"
    ALL = "all"