from dataclasses import dataclass

from pydantic import BaseModel

from app.models.call_record import CallRecord


@dataclass(frozen=True)
class ModelResult[T: BaseModel]:
    """A valid answer, and what it cost."""

    value: T
    record: CallRecord
