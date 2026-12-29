# 6. Trips are saved in PostgreSQL

Status: accepted, 2026-12-29

## Context

Planning a trip takes several model calls, and it stops to wait for the user's answers. If the app restarts
in between, the user should not have to start again, and we should not pay for the same calls twice. A
finished trip must also open again later, so that it can be changed.

LangGraph can save the state of a trip after every step, with a part called a checkpointer. We looked at
these places for it:

- **Memory:** nothing to install, but every trip is gone after a restart.
- **Redis:** we already use it, but only as a cache. We must be able to empty a cache without losing trips.
- **PostgreSQL:** needs a running server, but it is made for data that must not be lost. LangGraph has a
  ready checkpointer for it.

## Decision

Save trips in PostgreSQL, in two parts:

- **LangGraph's own tables** hold the full state of each trip after every step. This is the only place with
  the plan.
- **Our `trips` table** holds only what a list shows: ID, title, status and two dates. LangGraph's tables
  are not made for showing a list.

LangGraph creates its own tables, and Alembic creates ours. One setup script runs both.

A new trip in the terminal script still works without PostgreSQL. It is kept in memory, and the user is told
that it will not be saved. Opening a saved trip without PostgreSQL gives an error, because there is nothing
to open.

## Consequences

- A trip continues after a restart at the step where it stopped. Finished steps are not paid for again.
- The two parts are not saved in one transaction, so the list can be behind for a moment. The state is the
  truth, and the list is corrected when the trip is used again.
- Saved trips must still load after our code changes. A new field needs a default value, and a trip that
  cannot be read gives a clear error instead of a half-empty plan.
- LangGraph keeps the state of every step, so a trip that is changed often takes more and more space.
- Saved trips contain the user's words and food needs. They are never logged, and deleting a trip removes it
  from all tables.
- There is no login yet, so anyone who knows a trip's ID can open it. The app never returns a list of
  everyone's trips.
- Two windows can continue the same trip at the same time. This needs a lock before the API is public.
- On Windows, psycopg does not work with the default event loop, so the app must start with a different one.
