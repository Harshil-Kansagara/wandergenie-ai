from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from app.enums.diet import Diet
from app.enums.edit_kind import EditKind
from app.enums.failure_reason import FailureReason
from app.enums.pace import Pace
from app.models.call_record import CallRecord
from app.models.conversation import DetailsReply, PlaceReply, Question
from app.models.daily_weather import DailyWeather
from app.models.edit import Edit, EditRequest
from app.models.location import BoundingBox, Location
from app.models.place import Place
from app.models.plan import DayPlan, Problem, Stop
from app.models.plan_version import PlanVersion
from app.models.trip import TripRequest
from app.models.trip_failure import TripFailure


def make_serializer() -> JsonPlusSerializer:
    """Return a serializer that may load our own types, for any checkpointer.

    Every type of ours in TripState or in an interrupt must be listed. LangGraph turns any other
    one into a dictionary or plain text, and only logs a warning.
    """
    return JsonPlusSerializer(
        allowed_msgpack_modules=[
            TripRequest,
            Diet,
            Pace,
            FailureReason,
            CallRecord,
            DailyWeather,
            BoundingBox,
            Location,
            Place,
            DayPlan,
            Problem,
            Stop,
            Question,
            DetailsReply,
            PlaceReply,
            TripFailure,
            EditKind,
            EditRequest,
            Edit,
            PlanVersion,
        ]
    )
