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

    # True means offered and False means not offered. A missing diet means not stated.
    diet_options: dict[Diet, bool] = Field(default_factory=dict)

    # Set for well-known places, so PlaceRanker can put them first.
    wikidata_id: str | None = None

    @property
    def serves_food(self) -> bool:
        return self.kind in ("restaurant", "cafe")
