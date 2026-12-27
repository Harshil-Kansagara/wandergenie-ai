import math

from app.models.place import Place

# The estimates are on the low side on purpose: a travel time that is too long gives a false error.

# Estimate, 2026-12-26. On most longer trips we compared in India, the roads were 1.1 to 1.25.
ROAD_FACTOR = 1.2
# Sourced, 2026-12-26: the average of 154 Indian cities is 24.4 km/h (World Bank paper 8546).
CITY_KMH = 25
# Estimate, 2026-12-26: longer trips leave the city, where traffic is faster.
CITY_KM = 10
# Estimate, 2026-12-26. Gives 1 h 36 min for Panaji to Palolem. Published times: 1 h to 1 h 50 min.
HIGHWAY_KMH = 50
EARTH_RADIUS_KM = 6371


def road_km(start: Place, end: Place) -> float:
    return straight_km(start, end) * ROAD_FACTOR


def straight_km(start: Place, end: Place) -> float:
    """Return the distance on the globe, without roads."""
    lat1 = math.radians(start.latitude)
    lat2 = math.radians(end.latitude)
    delta_lat = lat2 - lat1
    delta_lon = math.radians(end.longitude - start.longitude)

    # The haversine formula, because a degree of longitude is shorter away from the equator.
    a = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    )
    central_angle = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return EARTH_RADIUS_KM * central_angle


def travel_minutes(km: float) -> float:
    """Return the time by road: the first CITY_KM at city speed, and the rest at highway speed."""
    city_km = min(km, CITY_KM)
    highway_km = max(0, km - CITY_KM)
    return city_km / CITY_KMH * 60 + highway_km / HIGHWAY_KMH * 60
