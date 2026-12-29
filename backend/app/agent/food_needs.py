from app.agent.clean_text import clean_text
from app.models.edit import EditRequest
from app.models.trip import TripRequest


def change_needs(trip: TripRequest, edit: EditRequest) -> TripRequest:
    """Return the trip with the needs of the edit added and removed. All others stay.

    Code does this and not the model, because a forgotten allergy is dangerous.
    """
    diet = trip.diet
    # Removing a need from an unknown diet does not mean that the group eats everything.
    if diet is not None or edit.add_diet:
        diet = ((diet or set()) - edit.remove_diet) | edit.add_diet

    other = [
        need
        for number, need in enumerate(trip.other_diet, start=1)
        if number not in edit.remove_other_diet
    ]
    known = {clean_text(need).casefold() for need in other}
    for need in map(clean_text, edit.add_other_diet):
        if need and need.casefold() not in known:
            known.add(need.casefold())
            other.append(need)
    return trip.model_copy(update={"diet": diet, "other_diet": other})


def list_needs(trip: TripRequest) -> list[str]:
    """Return every food need as short text, such as "gluten free"."""
    known = sorted(diet.replace("_", " ") for diet in trip.diet or ())
    return [*known, *map(clean_text, trip.other_diet)]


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
