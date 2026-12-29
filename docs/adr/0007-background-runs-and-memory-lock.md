# 7. A trip is planned in the background, with a lock in memory

Status: accepted, 2026-12-29

## Context

Planning a trip takes many seconds, and every step can be a paid model call. The browser gets each step
over one open connection. Two things can go wrong:

- **The connection is lost.** FastAPI then cancels the request at once, also in the middle of a model call.
  The call is paid for, but its answer is lost.
- **Two actions run at the same time**, after a double click or in two windows. The trip would be planned and
  paid for twice, and the two could overwrite each other's steps.

For the lock, we compared two places:

- **Memory:** a set with the IDs of the trips that are busy. It is simple, and it is empty again after a
  crash. It only works inside one server process.
- **PostgreSQL:** an advisory lock works for all processes. But it needs an open connection for every trip
  that is being planned, and the app has only 5. If that connection is lost, the lock is gone while the
  planning continues.

## Decision

Each action runs in its own background task. The request only listens to it.

1. The task takes the lock, and then checks if the action is possible.
2. The request waits for these checks, so it can still answer with an error such as 409.
3. Then the task sends its steps, and the request passes them to the browser.
4. If the browser leaves, the task finishes and saves its step, and then stops. Resume continues the trip.
5. The task holds the lock until its last save.

The lock is in memory, and the app runs as one process.

A second action never waits. It is refused, because after waiting the plan could be different from the one
the user saw. Every question also has its own ID, so a late second click cannot answer the next question.

## Consequences

- A step that is paid for is saved, also when the connection is lost.
- After a lost connection, the trip stays busy until its step is done. That can take a minute if the model
  asks us to wait. The page must wait for this before it resumes.
- Deleting is refused while a trip is being planned, so no step can save something after it was deleted.
- When the server stops normally, it waits for the running steps. After a crash, the lock is gone and the
  trip is unfinished, so resume works. Only the step that was running is lost.
- The terminal script is another process. It can still change a trip that the app is planning.

### What must change for a second process

- `TripLock` must use PostgreSQL. A row with an expiry time, renewed while the trip is planned, needs no
  open connection. After a crash, the trip is free when that time is over.
- A run must then notice when it has lost its lock, and stop before it saves another step.
- "Is it running?" must be read from the same place, because each process only knows its own runs.
- The limit for runs at the same time must count the runs of all processes.
