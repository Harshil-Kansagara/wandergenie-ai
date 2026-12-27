# 1. The model chooses places by ID

Status: accepted, 2026-12-24

## Context

A language model can invent places, prices and opening hours that look real. A traveller can't tell
which details are made up, and neither can our checks if the plan is only text.

## Decision

The model gets a list of real places from OpenStreetMap and refers to them only by ID. A `Stop` holds a
place ID, a start time, an end time and a reason. It has no name or price, and unknown fields are
rejected. Code adds the name and an estimated price afterwards.

## Consequences

- An invented place is easy to detect: its ID is not in the list.
- The facts shown for a place come from our data, not from the model.
- The model can only suggest places in the list, so a gap in OpenStreetMap is a gap in the plan.
- The list makes every prompt longer, so it has to be kept short.
- An answer with one extra field is rejected and must be requested again, which costs time and money.
- The `reason` is still free text, so it can contain a wrong claim. IDs do not prevent that.
