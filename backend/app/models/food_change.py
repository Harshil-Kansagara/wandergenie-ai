from pydantic import BaseModel, Field

from app.enums.diet import Diet


class FoodChange(BaseModel):
    """Only the food needs that change. Code keeps all others, so none can be forgotten."""

    add_diet: set[Diet] = Field(default_factory=set)
    remove_diet: set[Diet] = Field(default_factory=set)
    add_other_diet: list[str] = Field(default_factory=list)
    # The numbers of the needs in the prompt.
    remove_other_diet: list[int] = Field(default_factory=list)
