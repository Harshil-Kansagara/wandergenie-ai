# 4. Repair what is certain, warn about the rest

Status: accepted, 2026-12-27. Updated 2026-12-28 with the seventh check and the repair limits.

## Context

Seven checks look for problems in every plan: known places, number of stops, opening hours, diet, travel
time, weather and budget. Each repair of a day is a model call. The agent has at most 3 rounds of repairs
and 9 day repairs for a trip, so it must not waste them.

Much of our data is missing. Of the 80 places we list for Goa, only 10 state their opening hours. If
"unknown" counted as a pass, the plan would look safer than it is. If it counted as an error, almost every
plan would fail, and the agent could rarely fix it, because most other places have the same gap.

## Decision

A check gives one of two results:

- **Error:** the problem is certain and the agent can fix it. The agent repairs the plan.
- **Warning:** the problem is not certain, or the agent cannot fix it. The user is told.

Unknown is never a pass and never an error. For example:

| Situation | Result |
|---|---|
| The museum is closed at that time | Error |
| The opening hours are not known | Warning |
| A day has too few stops, and there are places to add | Error |
| A day has too few stops, and no suitable places are left | Warning |
| Heavy rain on a beach day, and another day is dry | Error |
| Heavy rain on every day | Warning, because moving the visit does not help |
| The plan costs more than 20% over the budget | Error |
| Food alone costs more than the budget | Warning, because the agent cannot make food cheaper |

Estimates, such as travel times and prices, are on the low side on purpose, so that an error is more
certain.

## Consequences

- The agent uses its repairs only on problems it can solve.
- The user sees what we do not know, and can check it before the trip.
- There can be many warnings. Warnings about several places are grouped into one, such as "Check opening
  hours for 5 places", but a user may still ignore them.
- Because the estimates are low, a tight plan can pass, and a real trip can cost or take more.
- A plan can still have errors when the repairs stop: at a limit, after a round that did not help, or when
  a model call fails. The user then gets the plan with those problems listed.
- The limits, such as 20 mm of rain and 20% over the budget, are our own choices and may need changing.
