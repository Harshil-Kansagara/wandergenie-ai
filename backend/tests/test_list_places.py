import pytest

from scripts.list_places import full_name
from tests.test_place_source import SMALL_CITY


@pytest.mark.parametrize(
    ("name", "country", "expected"),
    [
        ("Goa", "India", "Goa, India"),
        ("Singapore", "Singapore", "Singapore"),
        ("Goa", None, "Goa"),
    ],
)
def test_full_name_has_the_country(name: str, country: str | None, expected: str) -> None:
    location = SMALL_CITY.model_copy(update={"name": name, "country": country})
    assert full_name(location) == expected
