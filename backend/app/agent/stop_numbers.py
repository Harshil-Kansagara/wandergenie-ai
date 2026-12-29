from app.models.plan import DayPlan


def number_stops(days: list[DayPlan]) -> dict[str, int]:
    """Return a number for each place in the plan, by its ID. The same place has one number."""
    place_ids = dict.fromkeys(stop.place_id for day in days for stop in day.stops)
    return {place_id: number for number, place_id in enumerate(place_ids, start=1)}
