from pydantic import BaseModel, Field


class BoundingBox(BaseModel):
    """A rectangle on the map. West and east are longitudes, south and north are latitudes."""

    west: float = Field(ge=-180, le=180)
    south: float = Field(ge=-90, le=90)
    east: float = Field(ge=-180, le=180)
    north: float = Field(ge=-90, le=90)


class Location(BaseModel):
    """A trip destination, and the area to search for places."""

    name: str
    # Such as "Jaipurr, Boudh, India", so that the user can see which place was found.
    full_name: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    box: BoundingBox

    # Geoapify's ID for the exact boundary of this location.
    place_id: str
    # A state is searched by its boundary, and any other location by its box.
    is_state: bool
    # Such as "IN-GA" for Goa. Used to drop places from neighbouring states.
    region_code: str | None = None
    # None when Geoapify does not give one.
    country: str | None = None
