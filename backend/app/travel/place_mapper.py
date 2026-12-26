from typing import Any

from app.enums.diet import Diet
from app.models.place import Place

OSM_TYPES = {"n": "node", "w": "way", "r": "relation"}

# Checked in this order: a museum in an old manor is a museum.
KIND_TAGS = ("tourism", "natural", "historic", "leisure", "amenity")
GENERAL_VALUES = {"attraction", "yes", "no"}

INDOOR_KINDS = {"restaurant", "cafe", "museum"}
OUTDOOR_KINDS = {"beach", "viewpoint", "park"}

DIET_VALUES = {"yes": True, "only": True, "no": False}


class PlaceMapper:
    """Turns Geoapify results into places."""

    def to_place(self, result: dict[str, Any]) -> Place | None:
        """Turn one item of "features" in a Geoapify Places response into a Place.

        Returns None if it has no name, coordinates or OpenStreetMap ID.
        """
        properties = result.get("properties", {})
        raw = properties.get("datasource", {}).get("raw", {})
        # Geoapify sends all-digit values as numbers, so turn every tag back into text.
        tags = {key: str(value) for key, value in raw.items()}

        name = tags.get("name:en") or tags.get("name")
        latitude, longitude = properties.get("lat"), properties.get("lon")
        osm_type, osm_id = OSM_TYPES.get(tags.get("osm_type", "")), tags.get("osm_id")
        if not name or latitude is None or longitude is None or not osm_type or not osm_id:
            return None

        kind = self._kind(tags)
        return Place(
            id=f"{osm_type}/{osm_id}",
            name=name,
            kind=kind,
            latitude=latitude,
            longitude=longitude,
            opening_hours=tags.get("opening_hours"),
            indoor=self._indoor(kind),
            diet_options=self._diet_options(tags),
            wikidata_id=tags.get("wikidata"),
        )

    def _kind(self, tags: dict[str, str]) -> str:
        """Return the tag value that says most about the place."""
        if tags.get("amenity") in ("restaurant", "cafe"):
            return tags["amenity"]
        for key in KIND_TAGS:
            if key in tags and tags[key] not in GENERAL_VALUES:
                return tags[key]
        if tags.get("historic") == "yes" and "tourism" not in tags:
            return "historic"
        return "attraction"

    def _indoor(self, kind: str) -> bool | None:
        """Return None when the kind does not make it clear, such as a fort."""
        if kind in INDOOR_KINDS:
            return True
        if kind in OUTDOOR_KINDS:
            return False
        return None

    def _diet_options(self, tags: dict[str, str]) -> dict[Diet, bool]:
        """Return the diets the tags state. Vegan food is also vegetarian."""
        options = {
            diet: DIET_VALUES[tags[f"diet:{diet}"]]
            for diet in Diet
            if tags.get(f"diet:{diet}") in DIET_VALUES
        }
        vegan, vegetarian = options.get(Diet.VEGAN), options.get(Diet.VEGETARIAN)
        if vegan and vegetarian is False:  # a contradiction, so trust neither
            del options[Diet.VEGAN], options[Diet.VEGETARIAN]
        elif vegan:
            options[Diet.VEGETARIAN] = True
        elif vegetarian is False:
            options[Diet.VEGAN] = False
        return options
