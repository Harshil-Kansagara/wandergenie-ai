import pytest

from app.agent.trip_title import write_title
from app.enums.diet import Diet
from app.models.trip import TripRequest


@pytest.mark.parametrize(
    ("destination", "days", "expected"),
    [
        (None, None, "New trip"),
        (" ", 2, "New trip"),
        ("Goa", None, "Trip to Goa"),
        ("Goa", 1, "1 day in Goa"),
        ("Goa", 3, "3 days in Goa"),
    ],
)
def test_title(destination: str | None, days: int | None, expected: str) -> None:
    assert write_title(TripRequest(destination=destination, days=days)) == expected


def test_title_has_no_private_details() -> None:
    request = TripRequest(destination="Goa", days=2, diet={Diet.VEGAN}, other_diet=["nut allergy"])
    assert write_title(request) == "2 days in Goa"
