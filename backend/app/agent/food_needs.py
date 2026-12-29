from app.agent.clean_text import clean_text
from app.models.food_change import FoodChange
from app.models.trip import TripRequest


def change_needs(trip: TripRequest, change: FoodChange) -> TripRequest:
    """Return the trip with these needs added and removed. All others stay.

    Code does this and not the model, because a forgotten allergy is dangerous.
    """
    diet = trip.diet
    # Removing a need from an unknown diet does not mean that the group eats everything.
    if diet is not None or change.add_diet:
        diet = ((diet or set()) - change.remove_diet) | change.add_diet

    other = [
        need
        for number, need in enumerate(trip.other_diet, start=1)
        if number not in change.remove_other_diet
    ]
    known = {clean_text(need).casefold() for need in other}
    for need in map(clean_text, change.add_other_diet):
        if need and need.casefold() not in known:
            known.add(need.casefold())
            other.append(need)
    return trip.model_copy(update={"diet": diet, "other_diet": other})


def list_needs(trip: TripRequest) -> list[str]:
    """Return every food need as short text, such as "gluten free"."""
    known = sorted(diet.replace("_", " ") for diet in trip.diet or ())
    return [*known, *map(clean_text, trip.other_diet)]


def write_for_model(trip: TripRequest) -> dict[str, str]:
    """Return the needs for a prompt. The others have the numbers that remove_other_diet uses."""
    known = [diet.replace("_", " ") for diet in sorted(trip.diet or ())]
    others = [f"{n} {clean_text(need)}" for n, need in enumerate(trip.other_diet, start=1)]
    return {"diet": ", ".join(known) or "none", "other_diet": ", ".join(others) or "none"}


def write_needs(trip: TripRequest) -> str:
    """Return one line for the user. "none" only if the user said so."""
    return ", ".join(list_needs(trip)) or ("not stated" if trip.diet is None else "none")


def explain_change(old: TripRequest, new: TripRequest) -> list[str]:
    """Say which needs apply now and which do not, so that the user notices a mistake."""
    notes = [f"Food needs that apply now: {write_needs(new)}."]
    left = list_needs(new)
    if removed := [need for need in list_needs(old) if need not in left]:
        notes.append(f"Food needs that no longer apply: {', '.join(removed)}.")
    return notes
