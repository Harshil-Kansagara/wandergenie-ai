import re
from collections.abc import Iterable

from app.models.place import Place

# The start of a word the user may say, and the kinds of place that fit. Only the start, so that
# "religio" matches both "religion" and "religious". A kind that is not here still matches its own
# name, such as "zoo".
INTEREST_KINDS = {
    "histor": {
        *("museum", "fort", "castle", "ruins", "archaeological_site", "monument", "memorial"),
        *("historic", "palace", "manor", "tomb"),
    },
    "art": {"museum", "gallery", "artwork"},
    "galler": {"gallery"},  # "galleries" does not start with "gallery"
    "temple": {"place_of_worship"},
    "church": {"place_of_worship"},
    "mosque": {"place_of_worship"},
    "religio": {"place_of_worship"},
    "spiritual": {"place_of_worship"},
    "nature": {"park", "beach", "viewpoint", "garden", "nature_reserve", "peak"},
    "wildlife": {"zoo", "nature_reserve", "aquarium"},
    "animal": {"zoo", "nature_reserve", "aquarium"},
    "view": {"viewpoint"},
}
_STARTS = tuple(INTEREST_KINDS)


def is_kind(place: Place, words: str) -> bool:
    """Say if a place fits the user's words, such as a fort for "history"."""
    own_name = place.kind.replace("_", " ")
    return any(
        word.startswith(own_name)
        or any(word.startswith(start) and place.kind in INTEREST_KINDS[start] for start in _STARTS)
        for word in _split(words)
    )


def is_known(words: str, places: Iterable[Place]) -> bool:
    """Say if we can tell which places fit the words. False for "romantic places"."""
    return any(word.startswith(_STARTS) for word in _split(words)) or any(
        is_kind(place, words) for place in places
    )


def _split(words: str) -> list[str]:
    return re.findall(r"\w+", words.casefold())
