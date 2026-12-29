from app.agent.clean_text import clean_text
from app.models.place import Place
from app.models.plan import Stop
from app.models.trip import TripRequest

UNKNOWN = "not stated, so ask before you go"


def explain_meal(stop: Stop, places: dict[str, Place], request: TripRequest) -> Stop:
    """Replace the reason of a meal with our data. A sight keeps the reason of the model."""
    place = places.get(stop.place_id)
    if place is None or not place.serves_food:
        return stop
    return stop.model_copy(update={"reason": write_meal_reason(place, request)})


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
    needs += [(clean_text(need), UNKNOWN) for need in request.other_diet]
    if not needs:
        return "A place to eat."
    # Not capitalize(), because it would turn "no MSG" into "No msg".
    return " ".join(f"{need[0].upper()}{need[1:]}: {answer}." for need, answer in needs)
