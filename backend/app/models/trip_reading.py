from app.models.food_change import FoodChange
from app.models.trip_details import TripDetails


# The docstring is sent to the model as part of the JSON schema. The fields of the last base come
# first.
class TripReading(FoodChange, TripDetails):
    """What the user says about the trip. Use null for everything they did not say."""

    # The user says that the group eats everything.
    no_restrictions: bool = False
