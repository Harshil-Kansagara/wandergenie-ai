# 3. One agent with fixed steps

Status: accepted

## Context

Planning a trip has several jobs: understand the request, find places and weather, draft each day, check
the plan and repair it. There are three common ways to build this:

- **Several agents**, such as a planner, a weather agent and a reviewer that talk to each other.
- **One agent that chooses its own tools**, and decides after each result what to call next.
- **One agent with fixed steps**, where code calls the tools and the model is used only where a choice or
  an understanding of language is needed.

Every trip needs the same data in the same order. Our checks are ordinary code, so a second model is not
needed to review the plan. The free Groq plan allows 100 requests a day, and Groq does not support tool
calls together with typed output.

## Decision

Use one agent, built as a LangGraph graph with fixed steps. The model is used for four jobs: understand the
request, draft a day, repair a day, and work out which days an edit changes. Each job has its own
instructions and returns a typed answer.

The model never calls a tool. Code gets the places and weather and gives them to the model. Code also runs
the checks and decides what happens next: finish, or repair the failing days, at most 3 times.

## Consequences

- The same request always follows the same steps, so it is easier to test and to find a mistake.
- A 3-day trip needs at least 4 model calls: one to understand it and one for each day. Several agents
  would need more, because they also have to talk to each other.
- The model cannot forget the weather or search for places again and again.
- A model never approves its own plan. The checks do, and they give the same result every time.
- The agent can do only what the graph allows. A new ability, such as booking a hotel, needs a new step.
- The days are drafted one at a time, so the code must stop the same place from being used on two days.
- If the jobs become very different or need to run separately, this decision should be looked at again.
