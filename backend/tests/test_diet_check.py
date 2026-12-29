import pytest

from app.checks.diet_check import DietCheck
from app.enums.diet import Diet
from app.models.place import Place
from app.models.plan import Problem
from tests.helpers.plan_data import make_context, make_place, make_stop

VEG, HALAL = Diet.VEGETARIAN, Diet.HALAL


def make_restaurant(options: dict[Diet, bool], kind: str = "restaurant") -> Place:
    return make_place("node/1", name="Spice Garden", kind=kind, diet_options=options)


def check(place: Place, diet: set[Diet] | None, *other_diet: str) -> list[Problem]:
    """Check a trip that visits this place on day 2."""
    context = make_context(
        [], [make_stop(place.id)], places=[place], diet=diet, other_diet=list(other_diet)
    )
    return DietCheck().find_problems(context)


@pytest.mark.parametrize("diet", [{VEG}, {VEG, HALAL}])
def test_place_that_offers_every_diet_is_fine(diet: set[Diet]) -> None:
    assert check(make_restaurant({VEG: True, HALAL: True}), diet) == []


@pytest.mark.parametrize("kind", ["restaurant", "cafe"])
def test_place_that_states_no_is_an_error(kind: str) -> None:
    [problem] = check(make_restaurant({VEG: False}, kind), {VEG})
    assert problem.severity == "error"
    assert problem.check == "diet"
    assert problem.day == 2
    assert problem.place_ids == ["node/1"]
    assert "Spice Garden" in problem.message
    assert "vegetarian" in problem.message


@pytest.mark.parametrize("kind", ["restaurant", "cafe"])
def test_place_that_does_not_state_the_diet_is_a_warning(kind: str) -> None:
    [problem] = check(make_restaurant({}, kind), {VEG})
    assert problem.severity == "warning"
    assert problem.check == "diet"
    assert problem.day == 2
    assert problem.place_ids == ["node/1"]
    assert "Spice Garden" in problem.message
    assert "vegetarian" in problem.message


def test_one_missing_diet_is_a_warning_about_that_diet() -> None:
    [problem] = check(make_restaurant({VEG: True}), {VEG, HALAL})
    assert problem.severity == "warning"
    assert "halal" in problem.message
    assert "vegetarian" not in problem.message


@pytest.mark.parametrize("options", [{HALAL: False}, {VEG: True, HALAL: False}])
def test_one_no_is_an_error_whatever_the_other_diets_say(options: dict[Diet, bool]) -> None:
    [problem] = check(make_restaurant(options), {VEG, HALAL})
    assert problem.severity == "error"
    assert "halal" in problem.message


def test_diet_the_group_does_not_need_is_ignored() -> None:
    assert check(make_restaurant({VEG: True, HALAL: False}), {VEG}) == []


@pytest.mark.parametrize("options", [{}, {VEG: False}])
def test_group_without_restrictions_has_no_problems(options: dict[Diet, bool]) -> None:
    assert check(make_restaurant(options), set()) == []


def test_unknown_group_diet_is_one_warning_for_the_trip() -> None:
    first, second = make_restaurant({VEG: False}), make_place("node/2", kind="cafe")
    context = make_context(
        [make_stop("node/1")], [make_stop("node/2")], places=[first, second], diet=None
    )
    [problem] = DietCheck().find_problems(context)
    assert problem.severity == "warning"
    assert problem.check == "diet"
    assert problem.day is None
    assert problem.place_ids == []


@pytest.mark.parametrize("diet", [None, set()])
def test_other_diet_is_one_warning_for_the_trip(diet: set[Diet] | None) -> None:
    [problem] = check(make_restaurant({}), diet, "nut allergy", "Jain")
    assert problem.severity == "warning"
    assert problem.check == "diet"
    assert problem.day is None
    assert problem.place_ids == []
    assert "nut allergy, Jain" in problem.message


def test_other_diet_does_not_hide_the_known_diets() -> None:
    problems = check(make_restaurant({VEG: False}), {VEG}, "Jain")
    assert [(p.day, p.severity) for p in problems] == [(None, "warning"), (2, "error")]


def test_sights_are_not_checked() -> None:
    assert check(make_place("node/1", kind="museum"), {VEG}) == []


def test_unknown_place_is_left_to_the_known_places_check() -> None:
    context = make_context([make_stop("node/99")], places=[], diet={VEG})
    assert DietCheck().find_problems(context) == []


def test_every_stop_is_checked() -> None:
    no, unknown = make_restaurant({VEG: False}), make_place("node/2", kind="cafe")
    context = make_context(
        [make_stop("node/1"), make_stop("node/2", "12:00", "13:00")],
        [make_stop("node/2")],
        places=[no, unknown],
        diet={VEG},
    )
    problems = DietCheck().find_problems(context)
    assert [(p.day, p.severity, p.place_ids) for p in problems] == [
        (1, "error", ["node/1"]),
        (1, "warning", ["node/2"]),
        (2, "warning", ["node/2"]),
    ]
