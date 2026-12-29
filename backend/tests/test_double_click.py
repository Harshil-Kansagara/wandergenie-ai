import asyncio

from app.core.config import Settings
from tests.helpers.api import confirm, open_api, read_events, start_trip
from tests.helpers.trip_service import Service


def test_two_confirmations_plan_only_once(settings: Settings) -> None:
    """The user clicks twice, so two requests confirm the same question at the same time.

    One gets the plan, and the other is refused. Nothing is planned, paid for or counted twice.
    """

    async def work() -> None:
        service = Service()
        async with open_api(settings, service) as client:
            trip_id, question_id = await start_trip(client)
            responses = await asyncio.gather(
                confirm(client, trip_id, question_id), confirm(client, trip_id, question_id)
            )

        planned, refused = sorted(responses, key=lambda response: response.status_code)
        assert read_events(planned)[-1][0] == "plan"
        assert (refused.status_code, refused.json()["code"]) == (409, "busy")
        assert service.drafts() == 2  # one for each day
        assert [kind for kind, _ in service.limits.counted] == ["trip"]

    asyncio.run(work())
