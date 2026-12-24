from pydantic import BaseModel, Field

from app.enums.diet import Diet


class Place(BaseModel):
    """A real place from OpenStreetMap. The model refers to it only by id."""

    id: str
    name: str
    kind: str

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)

    opening_hours: str | None = None
    indoor: bool | None = None

    # None means not stated. An empty set means the place is known to have none.
    diet_options: set[Diet] | None = None
