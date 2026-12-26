import re
from datetime import date, datetime, time
from typing import Literal

from opening_hours import OpeningHours, ParserError, State

from app.models.place import Place

HoursStatus = Literal["open", "closed", "unknown"]

HOLIDAY = re.compile(r"\b(PH|SH)\b")  # public and school holidays
OFF = re.compile(r"\b(off|closed)\b")
OPEN_AFTER_CLOSING = re.compile(r"-\s*\d{1,2}:\d{2}\+")  # such as "10:00-14:00+"


class OpeningHoursReader:
    """Reads OpenStreetMap opening hours. Only this class uses the opening_hours library."""

    def status(self, place: Place, day: date, start: time, end: time) -> HoursStatus:
        """Say if the place is open for the whole visit. A certainly closed part means "closed"."""
        text = place.opening_hours
        if not text or not text.strip() or self._is_misread(text):
            return "unknown"
        try:
            # The coordinates give the real sunrise and sunset.
            hours = OpeningHours(text, coords=(place.latitude, place.longitude))
        except ParserError:
            return "unknown"

        visit = list(hours.intervals(datetime.combine(day, start), datetime.combine(day, end)))
        if any(state == State.CLOSED for _, _, state, _ in visit):
            return "closed"

        # The library says "open" for an open end, a comment, or a day that may be a holiday.
        if "+" in text or HOLIDAY.search(text):
            return "unknown"
        if any(state == State.UNKNOWN or comment for _, _, state, comment in visit):
            return "unknown"
        return "open"

    def _is_misread(self, text: str) -> bool:
        """Return True for hours where the library can wrongly say "closed"."""
        if "||" in text or OPEN_AFTER_CLOSING.search(text):
            return True
        rules = [rule.strip() for rule in text.split(";")]
        if any(HOLIDAY.search(rule) and not OFF.search(rule) for rule in rules):
            return True
        # Only days that are off, such as "PH off". A plain "off" really means closed.
        return ":" not in text and all(OFF.search(rule) and not OFF.match(rule) for rule in rules)
