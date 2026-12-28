from datetime import datetime

from pydantic import BaseModel

from app.enums.trip_status import TripStatus


class TripSummary(BaseModel):
    """One trip in a list. Everything else about it is in the checkpoints."""

    id: str
    title: str
    status: TripStatus
    created_at: datetime
    updated_at: datetime
