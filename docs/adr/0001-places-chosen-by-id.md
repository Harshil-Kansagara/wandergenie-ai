# 1. The model chooses places by ID

Status: accepted, 2026-12-24. Updated 2026-12-28 with short numbers for the model and reasons for meals from
code.

## Context

A language model can invent places, prices and opening hours that look real. A traveller can't tell
which details are made up, and neither can our checks if the plan is only text.

## Decision

The model gets a list of real places from OpenStreetMap and refers to them only by ID. A `Stop` holds a
place ID, a start time, an end time and a reason. It has no name or price, and unknown fields are
rejected. Code adds the name and an estimated price afterwards.

The model sees short numbers, such as `1` to `15`, and not the OpenStreetMap IDs. It once left out the last
digit of `node/3623287293`. Code turns the numbers back into OpenStreetMap IDs as soon as the answer
arrives, so plans and checks only use the real IDs.

## Consequences

- An invented place is easy to detect: its number is not in the list.
- A wrong number that is in the list, such as `3` instead of `13`, is a real place that the model did not
  intend. No check can notice that. We accept this, because a short number is easier to copy correctly.
- The facts shown for a place come from our data, not from the model.
- The model can only suggest places in the list, so a gap in OpenStreetMap is a gap in the plan.
- The list makes every prompt longer, so it has to be kept short.
- An answer with one extra field is rejected and must be requested again, which costs time and money.
- The `reason` for a sight is still free text, so it can contain a wrong claim. IDs do not prevent that.
- The `reason` for a restaurant or cafe comes from code, because the model once wrote that a cafe suits
  vegetarians when the map did not say so. It only says what the map knows about the group's food needs, so
  it is less personal.
