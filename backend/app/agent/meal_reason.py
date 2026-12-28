from app.models.place import Place
from app.models.trip import TripRequest

UNKNOWN = "not stated, so ask before you go"


def write_meal_reason(place: Place, request: TripRequest) -> str:
    """Say what the map knows about each food need of the group, such as "Vegetarian: yes."

    The model does not write this, because it once said that a cafe suits vegetarians when the map
    did not.
    """
    answers = {True: "yes", False: "no", None: UNKNOWN}
    needs = [
        (diet.replace("_", " "), answers[place.diet_options.get(diet)])
        for diet in sorted(request.diet or ())
    ]
    if request.other_diet:
        needs.append((" ".join(request.other_diet.split()), UNKNOWN))
    if not needs:
        return "A place to eat."
    # Not capitalize(), because it would turn "no MSG" into "No msg".
    return " ".join(f"{need[0].upper()}{need[1:]}: {answer}." for need, answer in needs)
