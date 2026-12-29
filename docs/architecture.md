# Architecture

WanderGenie plans a trip from plain words. A model drafts the plan from real places, ordinary code checks it,
and the agent repairs only what failed.

## From the browser to the plan

```mermaid
flowchart LR
    browser["Browser"] -->|"HTTP request"| api["app/api<br/>HTTP only"]
    api -->|"events, one for each step"| browser
    api --> services["app/services<br/>lock, limits, background runs"]
    services --> agent["app/agent<br/>the LangGraph graph"]
    agent --> llm["app/llm<br/>the model"]
    agent --> travel["app/travel<br/>places and weather"]
    agent --> checks["app/checks<br/>ordinary code"]
    agent --> storage["app/storage<br/>PostgreSQL"]
    services --> storage
```

- **Every action runs in the background.** The request only listens to it. If the browser leaves, the current step
  is still finished and saved, and the trip can be continued later.
- **One action at a time for each trip.** A second one is refused.
- **Every step is saved** in PostgreSQL before the next one starts.

## The graph

LangGraph runs these steps. One graph does both jobs, and the start decides which step comes first. The names in
brackets are the node names in the code.

- **Blue:** asks the model
- **Yellow:** waits for the user
- **Purple:** gets places or weather
- **Green:** only our own code
- **↻:** can fail, for example when the model has reached its limit. The run then ends, and "resume" continues
  without repeating the steps that are done.

### Plan a new trip

```mermaid
flowchart TD
    start(["New trip"]) --> understand
    understand["↻ Read the request<br/>(understand)"]
    ask["Ask what is missing<br/>(ask)"]
    find["Find the place<br/>(find_location)"]
    confirm["Is this right?<br/>(confirm)"]
    travel["↻ Get places and weather<br/>(get_travel_data)"]
    draft["↻ Plan one day<br/>(draft_day)"]
    check["Check the plan<br/>(check)"]
    repair["↻ Repair the days with errors<br/>(repair)"]
    done(["Plan"])

    understand -->|"something is missing"| ask
    understand -->|"complete"| find
    ask -->|"answer"| understand
    ask -->|"skip"| find
    ask -->|"skip, but it is required"| ask
    find --> confirm
    confirm -->|"correction"| understand
    confirm -->|"other place"| find
    confirm -->|"yes"| travel
    confirm -->|"yes, but no place was found"| confirm
    travel -->|"no places found"| confirm
    travel --> draft
    draft -->|"next day"| draft
    draft -->|"all days planned"| check
    check -->|"errors, at most 3 rounds"| repair
    repair --> check
    check -->|"no errors, or no tries left"| done

    classDef model fill:#dbeafe,stroke:#2563eb,color:#111
    classDef user fill:#fef9c3,stroke:#ca8a04,color:#111
    classDef data fill:#ede9fe,stroke:#7c3aed,color:#111
    classDef code fill:#dcfce7,stroke:#16a34a,color:#111
    class understand,draft,repair model
    class ask,confirm user
    class find,travel data
    class check code
```

When tries run out, the user gets the best plan, with the problems that are left.

### Change a finished trip

```mermaid
flowchart TD
    start(["Change"]) --> read
    read["↻ Read the change<br/>(read_edit)"]
    prepare["Prepare a copy of the plan<br/>(prepare_edit)"]
    plan["↻ Plan one day again<br/>(plan_edit_day)"]
    check["Check the copy<br/>(check_edit)"]
    repair["↻ Repair one day<br/>(repair_edit)"]
    finish["Replace the plan with the copy<br/>(finish_edit)"]
    done(["Changed plan"])
    refused(["Plan stays as it is"])

    read -->|"possible"| prepare
    read -->|"not possible"| refused
    prepare -->|"days to plan"| plan
    prepare -->|"no day to plan"| check
    plan -->|"next day"| plan
    plan -->|"all planned"| check
    check -->|"errors on days that may change, at most 3 times"| repair
    repair --> check
    check -->|"nothing left to repair"| finish
    finish --> done

    classDef model fill:#dbeafe,stroke:#2563eb,color:#111
    classDef data fill:#ede9fe,stroke:#7c3aed,color:#111
    classDef code fill:#dcfce7,stroke:#16a34a,color:#111
    class read,plan,repair model
    class prepare data
    class check,finish code
```

Every change is made on a copy, so a change that fails never damages the plan. "Undo" goes back to the plan before
the last change. It needs no model, so it is not a step in the graph.

## Decisions

The reasons behind this design are in [adr/](adr/).
