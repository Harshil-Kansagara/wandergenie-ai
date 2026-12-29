"""Trips with every type of ours, and trips that an older version of the app saved."""

import base64
import json
from datetime import date, datetime, time
from itertools import groupby
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver

from app.agent.serializer import make_serializer
from app.agent.state import TripState
from app.enums.diet import Diet
from app.enums.edit_kind import EditKind
from app.enums.failure_reason import FailureReason
from app.enums.pace import Pace
from app.models.call_record import CallRecord
from app.models.edit import Edit, EditRequest
from app.models.plan import DayPlan
from app.models.plan_version import PlanVersion
from app.models.trip import TripRequest
from app.models.trip_failure import TripFailure
from tests.helpers.agent_data import make_failure, make_problem, make_state
from tests.helpers.plan_data import GOA, START, make_place, make_stop, make_weather
from tests.helpers.trip_data import NOW

DATA = Path(__file__).parents[1] / "data"


VERSION = PlanVersion(
    request=TripRequest(start_date=START, diet={Diet.VEGAN}),
    forecast=[weather for weather in make_weather(2).values() if weather],
    days=[DayPlan(date=START, stops=[make_stop("fort")])],
    problems=[make_problem("error")],
    unwanted={"cafe"},
)


def make_full_state() -> TripState:
    record = CallRecord(
        provider="fake",
        model="fake",
        answer_type="DayDraft",
        failure_reason=FailureReason.RATE_LIMIT,
    )
    return make_state(
        conversation=[HumanMessage("3 days in Goa", id="1"), AIMessage("When?", id="2")],
        request=TripRequest(start_date=START, diet={Diet.VEGAN, Diet.HALAL}, pace=Pace.PACKED),
        location=GOA,
        places={"fort": make_place("fort", diet_options={Diet.VEGAN: True})},
        forecast=[weather for weather in make_weather(2).values() if weather],
        days=[DayPlan(date=START, stops=[make_stop("fort", "09:00", "10:30")])],
        problems=[make_problem("error")],
        first_errors=[make_problem("error")],
        calls=[record],
        failure=make_failure(retry_at=NOW),
        edit=Edit(
            words="vegan now",
            request=EditRequest(kind=EditKind.DIET, add_diet={Diet.VEGAN}, start_date=START),
            plan=VERSION,
            locked_days={1},
            days_to_plan=[2],
            last_problem="The new day is the same as before.",
            repairs=1,
            failed_days={2},
        ),
        edit_notes=["Your food needs have changed."],
        unwanted={"museum"},
        previous=VERSION,
    )


def assert_same_state(loaded: TripState, state: TripState) -> None:
    """Equal is not enough: the plain text "vegan" is equal to Diet.VEGAN."""
    assert loaded == state
    assert type(loaded["request"].start_date) is date
    assert {type(diet) for diet in loaded["request"].diet} == {Diet}
    assert type(loaded["request"].pace) is Pace
    assert type(loaded["days"][0].stops[0].start) is time
    assert type(loaded["calls"][0].failure_reason) is FailureReason
    assert [type(diet) for diet in loaded["places"]["fort"].diet_options] == [Diet]
    assert type(loaded["failure"]) is TripFailure
    assert type(loaded["failure"].retry_at) is datetime
    assert loaded["failure"].retry_at.tzinfo is not None
    assert type(loaded["edit"].request) is EditRequest
    assert type(loaded["edit"].request.kind) is EditKind
    assert [type(diet) for diet in loaded["edit"].request.add_diet] == [Diet]
    assert type(loaded["edit"].plan) is type(loaded["previous"]) is PlanVersion
    assert type(loaded["previous"].days[0].stops[0].start) is time


async def load_old_trip(name: str, checkpointer: BaseCheckpointSaver, trip_id: str) -> None:
    """Put a trip from saved_trips_v1.json in the checkpointer, as the old version saved it.

    name: "waiting" for the confirmation, or "finished" with 2 days. Never save the file again
    with newer code, because then it no longer tests an old trip.
    """
    trips = json.loads((DATA / "saved_trips_v1.json").read_text())
    saved = make_serializer().loads_typed(("msgpack", base64.b64decode(trips[name])))
    config = {"configurable": {"thread_id": trip_id, "checkpoint_ns": ""}}
    checkpoint = saved["checkpoint"]
    config = await checkpointer.aput(
        config, checkpoint, saved["metadata"], checkpoint["channel_versions"]
    )
    for task_id, writes in groupby(saved["writes"], key=lambda write: write[0]):
        await checkpointer.aput_writes(config, [write[1:] for write in writes], task_id)
