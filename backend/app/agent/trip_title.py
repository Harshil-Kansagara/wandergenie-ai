from app.models.trip import TripRequest


def write_title(request: TripRequest) -> str:
    """Return a title for a list, such as "2 days in Goa". It has no other details."""
    place = (request.destination or "").strip()
    if not place:
        return "New trip"
    if request.days is None:
        return f"Trip to {place}"
    return f"1 day in {place}" if request.days == 1 else f"{request.days} days in {place}"
