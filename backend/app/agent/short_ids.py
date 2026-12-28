"""Numbers that stand for the places in a prompt.

The model once left out the last digit of a real ID such as "node/3623287293".
"""

from app.models.place import Place


def write_short_ids(places: list[Place]) -> dict[str, str]:
    """Return "1", "2" and so on for each real ID, in the order of the list."""
    return {place.id: str(number) for number, place in enumerate(places, start=1)}


def read_short_id(text: str, places: list[Place]) -> str:
    """Return the real ID. Any other text stays as it is, so that the checks report it."""
    real_ids = {short: real for real, short in write_short_ids(places).items()}
    return real_ids.get(text, text)
