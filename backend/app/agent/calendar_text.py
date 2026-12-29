from datetime import date, timedelta

from app.agent.prompts import write_date

MONDAY, SATURDAY = 0, 5


def write_calendar(today: date) -> dict[str, str]:
    """Return the dates that a prompt needs, because models are bad at calculating them."""
    coming_days = [today + timedelta(days=number) for number in range(1, 8)]
    weekend = next(day for day in coming_days if day.weekday() == SATURDAY)
    next_week = next(day for day in coming_days if day.weekday() == MONDAY)
    return {
        "today": write_date(today),
        "coming_days": ", ".join(write_date(day) for day in coming_days),
        "weekend": write_date(weekend),
        "next_week": write_date(next_week),
    }
