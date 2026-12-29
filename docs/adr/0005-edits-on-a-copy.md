# 5. An edit works on a copy of the plan

Status: accepted, 2026-12-29

## Context

A user can change a finished plan, such as "make day 2 cheaper" or "start one day later". An edit takes
several steps: read the words, plan some days again, check the whole plan and repair it. Each step can
fail. The model may not answer, the new day may be worse than the old one, or the app may stop.

There were three ways to do this:

- **Change the saved plan directly.** This is simple, but an edit that stops halfway leaves a plan with one
  new day and no new checks.
- **Plan the whole trip again.** This costs a model call for every day, and changes days the user liked.
- **Change a copy**, and replace the saved plan only at the end.

## Decision

An edit works on a copy. The copy has everything an edit can change: the request, the forecast, the days,
the problems and the places the user does not want. The last step replaces the saved plan with the copy,
and keeps the old plan for undo.

Before that, every check runs on the whole copy. An edit has at most 3 repairs. The days it must not change
are chosen once and stay the same until the edit is finished.

A wish and a fact are handled differently:

- **A wish**, such as a cheaper day, can be refused. If the second try is not good enough either, the old
  day stays and the user is told why.
- **A fact**, such as a new budget, food need or date, is always kept. Problems that cannot be repaired are
  listed, because refusing the fact would not make it less true.

## Consequences

- An edit that fails or stops never damages the saved plan. It can be continued or cancelled.
- The listed problems always belong to the plan the user sees.
- Undo needs no model call. A second undo brings the change back.
- Only one older plan is kept, so undo cannot go back two changes.
- The trip holds up to three plans during an edit: the saved one, the copy and the one for undo. This makes
  the saved data larger.
- A new field that an edit can change must be added to the copy too, or undo will not restore it.
- Code can check "cheaper" or "more temples", but not "more romantic". Then the day is changed, and the user
  is asked to look at it.
- Only one change can be made at a time. For several, the user is asked to send them one by one.
