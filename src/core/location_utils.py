from typing import Tuple
from src.domain.enums.location import LocationEnum


# Coordinates in (latitude, longitude)
_LOCATION_COORDINATES: dict[str, Tuple[float, float]] = {
    LocationEnum.ADDIS_ABABA.name: (8.9806, 38.7578),
    LocationEnum.ADAMA.name: (8.5400, 39.2716),
    LocationEnum.DUKEM.name: (8.8150, 38.9014),
    LocationEnum.BISHOFTU.name: (8.7520, 38.9785),
    LocationEnum.HAWASSA.name: (7.0504, 38.4956),
    LocationEnum.SHASHEMENE.name: (7.2000, 38.6000),
    LocationEnum.DJIBOUTI.name: (11.5721, 43.1456),
    LocationEnum.DEBRE_ZEIT.name: (8.7520, 38.9785),
    LocationEnum.DJIBOUTI_PORT.name: (11.6000, 43.1300),
}


def get_location_coordinates(location: str) -> Tuple[float, float]:
    """
    Returns (latitude, longitude) for given LocationEnum key.

    Example:
        origin = "ADAMA"
        lat, lng = get_location_coordinates(origin)
    """
    coords = _LOCATION_COORDINATES.get(location)

    if not coords:
        raise ValueError(f"Coordinates not configured for location: {location}")

    return coords
