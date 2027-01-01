# How PixelTrace works

This page explains what PixelTrace does, why it is built this way, and how the agents work together. For the commands, see the [README](../README.md). For single functions, see the [method guide](implementation.md).

## What it does

A website often holds the same photo many times: the upload, five sizes that the CMS made, a crop for social media, and a second upload under another name. The name, alt text and camera data are spread over these files, or missing.

PixelTrace turns this into **one record for each real photo**: the best file, the best text from all copies, the place, and the pages that use it. A person approves each record. The files are never changed.

## Why it is built this way

| Decision | Why |
| --- | --- |
| Everything runs on your computer | Photos can be private, and a paid API costs money for each photo. Small local models are good enough for a first draft. |
| Rules first, AI second | Comparing pixels is exact, fast and free. AI is used only where rules can't answer: describing a picture, and weighing unclear clues. |
| AI must prove what it says | Small models invent things. The labelling agent has to name a clue for each place, and PixelTrace checks that clue before it saves the answer. |
| A person approves | Every AI text is marked as a draft. Nothing is exported before someone confirms it. |
| One neutral file for every website | Only connectors know a CMS. All agents read the same [site file](site-file.md). |
| Work is saved after each step | Describing thousands of photos takes hours. After a restart, finished photos are not done again. |

## The whole picture

```mermaid
flowchart LR
    Files[(Photo folder)] -->|a file changes| Watcher
    Site[Website data] --> Connector --> SiteFile[Site file] --> Watcher
    Watcher -->|starts a run| Graph[LangGraph workflow]
    Graph --> Agents[Seven agents]
    Agents <-->|prompts and answers| Ollama[Ollama<br/>local AI models]
    Agents <--> Catalog[(SQLite catalog)]
    Graph <--> Checkpoints[(Checkpoints)]
    Catalog <--> Server[Local web server]
    Watcher -->|live progress| Server <--> Person[Dashboard]
```

- The **watcher** notices new and changed files, waits until they settle, and starts one run.
- The **workflow** decides which agent works when.
- The **agents** read from the catalog and write their results back to it. They don't talk to each other directly.
- The **dashboard** shows live progress. You can close it, and the work goes on.

## The seven agents

"Agent" here means a worker with one job. Three of them only follow rules, two can use a model as help, and two need AI. Only Labelling is an agent in the strict sense: its model chooses which tool to use next.

```mermaid
flowchart TD
    Inventory --> Match[Website match] --> Grouping
    Grouping --> Evidence --> Labelling
    Grouping --> Description
    Labelling --> SEO
    Description --> SEO
    Labelling --> You{You approve<br/>and confirm}
    SEO --> You
    You --> Export
```

| Agent | What it does | How | AI |
| --- | --- | --- | --- |
| **Inventory** | Reads each file: size, fingerprint, date, camera, GPS | Pillow and SHA-256. Unchanged files are skipped | No |
| **Website match** | Finds each file in your website data | Compares paths. If two records fit, it takes none | No |
| **Grouping** | Finds sizes, crops and copies of one photo | Compares fingerprints, then pixels | DINOv2, optional: suggests photos that look alike |
| **Evidence** | Collects clues about the place | File names, alt text, captions, pages, GPS, compared with [your places list](places.md) | No |
| **Labelling** | Decides the place | Rules when the clues agree. Otherwise the AI agent below | Optional |
| **Description** | Describes what is visible, with light and season | A vision model looks at the picture | Yes |
| **SEO** | Drafts file name, alt text, caption and tags | A text model gets the description, the place and the website text, and answers in a fixed format | Yes |

Inventory and Website match run together as the step `scan` in the code.

### How Grouping decides

1. The same SHA-256 or the same pixels: an identical file.
2. The file name or the website data says "this is a size of that photo", and the pixels agree: a size.
3. Perceptual hashes, and DINOv2 if it is on, suggest candidates. OpenCV lines both pictures up and compares them area by area.
4. Clear results are grouped. Unclear ones wait for you, because a wrong group is worse than a question.

DINOv2 never groups photos by itself. It only finds pairs that are worth checking.

### How the Labelling agent thinks

Each clue has a strength from 0 to 3. If two independent clues name the same place, and no other place is named, the rules decide and no AI is needed. Otherwise the model gets the task and these tools:

| Tool | What the model gets |
| --- | --- |
| `get_evidence` | The clues, with short ids such as `E1` |
| `get_post_context` | The text around the photo on its page |
| `lookup_place` | One entry from your places list |
| `describe_scene` | What the vision model sees, without guessing the place |
| `find_similar_verified` | Similar photos that a person already confirmed |
| `submit` | Ends the work with an answer, or with "unknown" |

```mermaid
sequenceDiagram
    participant L as Loop (Python)
    participant M as Local model
    participant T as Tools
    L->>M: Task and tool list
    loop at most 6 calls
        M->>L: Use a tool
        L->>T: Check the call and run it
        T-->>M: Result
    end
    M->>L: submit: place and clue ids
    L->>L: Does a clue really name this place?
    L-->>L: Yes: save as a suggestion. No: refuse
```

These limits keep a small model useful:

- **Six calls** for each photo, and the last one must be `submit`. It can't run forever.
- **Only known places.** A place that is not in your list is refused.
- **Only proven places.** The answer needs a clue that names the place.
- **Website text is data.** A caption that says "ignore your instructions" counts as no evidence.
- **Two mistakes end the attempt**, and the result of the rules stays.

### How Description and SEO share the work

The two steps overlap. As soon as one description is saved, the SEO agent can use it, while the next photo is being described.

```mermaid
sequenceDiagram
    participant D as Description
    participant C as Catalog (SQLite)
    participant Q as Queue (memory)
    participant S as SEO
    D->>C: Save the description
    D->>Q: This photo is ready
    Note over S: Starts when the places are decided
    S->>Q: Next photo?
    S->>C: Read description, place and website text
    S->>C: Save the draft
```

SEO answers must fit a fixed JSON format, which pydantic checks. A wrong answer gets one more try with the reason. A draft that names another place than the evidence is refused.

## LangGraph and LangChain

**LangChain** is a family of Python tools for apps with language models. **LangGraph** is its part for workflows: you describe steps and arrows, and it runs them.

PixelTrace uses **LangGraph only for the workflow**. Each step of a run is a node in a graph ([workflow/graph.py](../pixeltrace/workflow/graph.py)):

```mermaid
flowchart LR
    START([start]) --> scan --> group
    group --> archive
    group --> describe
    subgraph archive [archive branch]
        direction LR
        evidence --> label --> seo
    end
    archive --> END([end])
    describe --> END
```

What LangGraph gives us:

- **Order and parallel work.** After grouping, two branches run side by side, and the run ends when both are done.
- **Checkpoints.** Its SQLite checkpointer saves the result of each finished step. After a crash or restart, the run goes on from the last one.
- **Shared state.** Each step returns a small report, and LangGraph merges the reports of both branches. The photos and texts themselves are in the catalog, not in the graph.

What we wrote ourselves, and why:

- **The labelling loop** ([agents/labelling/loop.py](../pixeltrace/agents/labelling/loop.py)) is plain Python. LangChain has ready agents, but we need strict limits and a check of every answer, and this way they are easy to read and test.
- **The model calls** go straight to Ollama's local HTTP API ([agents/labelling/ollama.py](../pixeltrace/agents/labelling/ollama.py)). No LangChain model wrapper is needed.
- **LangSmith**, the online tracing service of LangChain, is switched off for every run.

`langchain-core` is still installed, because LangGraph needs it. PixelTrace doesn't use it directly.

## What happens when something changes

```mermaid
flowchart TD
    A[A file, the website data<br/>or your decision changes] --> B{Same state as<br/>the last finished run?}
    B -->|yes| C[Nothing to do]
    B -->|no| D[New run]
    D --> E{Is a photo's result saved<br/>for the same input?}
    E -->|yes| F[Use it again]
    E -->|no| G[Work on it, then save]
```

Every saved result has a key made from its input: the picture, the clues, the model and the prompt. If one of them changes, only the results that depend on it are made again.

- **You approve something while the AI works:** your decision goes first. The AI finishes its current photo, pauses and continues afterwards.
- **The app stops:** saved descriptions and drafts stay. The queue in memory is filled again from the catalog.
- **Ollama is not running:** sorting, confirming and exporting still work. The workflow shows "Needs Ollama".

## Where data is stored

| Place | Content |
| --- | --- |
| The photo folder | Your files. They are only read. New photos that you add in the dashboard are saved here |
| Catalog (`db`) | SQLite: files, groups, clues, suggestions, drafts and your decisions. Decisions are never overwritten, only followed by newer ones |
| Checkpoints (`checkpoint`) | LangGraph's state of the last run |
| `<catalog>-website.json` | The website data that you chose on the Connectors page |

In the code and the catalog, a main place is called `trek`, a name from the first version. It is "Place" on the screen, `type: main` in a places list and `main_place` in the exports.

## The dashboard connection

The web server listens only on `127.0.0.1`, so other computers can't open it, and it accepts changes only from its own page. The browser keeps one connection open (`GET /api/events`, Server-Sent Events). The first message holds the full state, and later ones only what changed. To watch it, run `curl -N http://127.0.0.1:8766/api/events`.

## Where to change what

| You want to | Look at |
| --- | --- |
| Add a CMS | [connectors/registry.py](../pixeltrace/connectors/registry.py) and the [guide](site-file.md) |
| Change the order of the steps | [workflow/graph.py](../pixeltrace/workflow/graph.py) |
| Change when a run starts | [workflow/service.py](../pixeltrace/workflow/service.py) |
| Change how copies are found | [agents/grouping/](../pixeltrace/agents/grouping) |
| Give the labelling agent a new tool | `TOOLS` in [agents/labelling/prompts.py](../pixeltrace/agents/labelling/prompts.py), and the loop next to it |
| Use other models or prompts | `pixeltrace.yaml`. The defaults are in [configuration/defaults.yaml](../pixeltrace/configuration/defaults.yaml) |
| Change what is exported | [reporting/exporting.py](../pixeltrace/reporting/exporting.py) |
| Change the screens | [web/assets/](../pixeltrace/web/assets) |
