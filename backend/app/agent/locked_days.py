from app.enums.edit_kind import EditKind
from app.models.edit import EditRequest
from app.models.plan import Problem


def choose_locked_days(edit: EditRequest, problems: list[Problem], day_count: int) -> set[int]:
    """Return the numbers of the days that this edit must not change.

    A change to some days locks all the others. Any other change locks the days without errors,
    but a budget that is too low locks none, because any day can become cheaper.
    problems and day_count: of the copy, after the change.
    """
    all_days = set(range(1, day_count + 1))

    if edit.kind == EditKind.DAYS:
        return all_days - set(edit.days)

    has_trip_error = any(
        problem.severity == "error" and problem.day is None for problem in problems
    )

    if edit.kind == EditKind.BUDGET and has_trip_error:
        return set()

    error_days = {
        problem.day
        for problem in problems
        if problem.severity == "error" and problem.day is not None
    }

    return all_days - error_days
