from app.agent.short_ids import read_short_id, write_short_ids
from tests.helpers.plan_data import make_place

PLACES = [make_place("node/3623287293"), make_place("way/12")]


def test_places_are_numbered_in_the_order_of_the_list() -> None:
    assert write_short_ids(PLACES) == {"node/3623287293": "1", "way/12": "2"}


def test_short_id_becomes_the_real_one() -> None:
    assert [read_short_id(text, PLACES) for text in ("1", "2")] == ["node/3623287293", "way/12"]


def test_other_text_stays_so_that_the_checks_report_it() -> None:
    for text in ("0", "3", "-1", "", "node/99"):
        assert read_short_id(text, PLACES) == text
