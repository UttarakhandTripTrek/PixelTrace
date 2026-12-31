# PixelTrace live architecture

[Open the architecture diagram](architecture.html) (Diagram Design default style).
It includes the [one-photo handoff](architecture.html#photo-handoff) and
[watcher restart recovery](architecture.html#restart-recovery).

Start the watcher from the project root.

```sh
.venv/bin/pixeltrace watch --config photosakshi.yaml
```

Add `--no-browser` to start the same watcher without opening a tab. The watcher
owns folder monitoring, running jobs, and SQLite checkpoints. The dashboard
subscribes to that process and can close and reconnect independently. Keep the
watcher process running for automatic intake.

## How a new photo moves through the system

1. **Watchfiles** detects a filesystem change. The watcher waits for files to
   settle, then signals a single archive refresh. Multiple arrivals can merge
   into that refresh.
2. **LangGraph** scans the archive and groups copies before forking. The
   `workflow_ready_groups` view releases singletons and confirmed main photos.
   Evidence and labels run alongside Qwen descriptions for released photos.
   Once labels are ready, SEO picks up committed descriptions while Qwen keeps
   working. Selecting a main photo records which copies were rejected and queues
   another run. The selection revision is included in the checkpoint fingerprint.
3. **SQLite** saves the catalog and the graph checkpoints in separate files.
   The catalog contains group membership, decisions, descriptions, and SEO
   drafts. Checkpoints let the watcher resume interrupted graph work.
4. **The update broker** wakes subscribers when watcher or matching state
   changes. The local HTTP server sends the updated JSON over Server-Sent Events (SSE). The dashboard updates the same workflow lanes,
   activity feed, and matching results from those messages.

## Add photos from the dashboard

Open **Add photos** and choose **Browse folder**, enter a local folder path,
or paste a direct HTTP(S) image URL. Browser folder uploads retain the selected
folder's relative paths. The app copies readable photos into a new batch folder
in the watched archive and queues a refresh. URL imports keep the filename from
the URL path, with an extension that matches the downloaded format. The batch
also stores the source URL without its query or fragment. Inventory can use
that address to match a WordPress attachment from the same host. The URL path
contributes a place clue, and the source address goes into the SEO draft context.
When the path identifies a known trek, SEO checks for draft references to a
different known trek. The URL alone cannot identify a pictured landmark.

## Queues and agent communication

- **Archive arrivals** use Watchfiles and a Python `threading.Event`. It is a
  wake-up signal. The watcher checks the current folder and coalesces changes
  into one scan.
- **Stage dependencies** use LangGraph. Agents write their results to SQLite
  and return progress and reports to the watcher.
- **Per-photo SEO** uses Python's in-process FIFO `queue.SimpleQueue`.
  Qwen commits a description to SQLite, then queues its image hash. SEO reads
  the saved description once its place labels are ready. Each graph attempt
  gets its own queue. On restart, cached descriptions repopulate the handoff.
- **Dashboard updates** use SSE. A browser subscribes to state changes and
  does not participate in the agent handoff.

## Finding photos

Review search uses one result per group and can match any member’s filename,
place labels, Qwen description, visual estimates, SEO text, or tags. SEO tags are
stored in the draft JSON and reviewer tags are stored separately. Older drafts
remain readable while the watcher backfills the new fields.

**Match photos** already takes a query image and returns exact or visually
verified copies. For a future **Similar photos** view, reuse the catalogued
DINOv2 embeddings to rank group keepers by visual similarity. Combine that
ranking with the existing trek, season, and tag filters. Keep duplicate
confirmation tied to the stricter pixel checks and reviewer decisions.

This fits a single local watcher. A durable broker such as Redis Streams is
worth considering when workers run in separate processes or machines and need
independent retries, acknowledgments, or replay. Today SQLite and LangGraph
already preserve the work needed to resume after interruption.

## Browser protocol

| Connection | Purpose |
| --- | --- |
| `GET /api/events` | One read-only SSE subscription carrying the dashboard’s JSON state. |
| `POST /api/pipeline/run`, `POST /api/archive/add`, `POST /api/match`, `POST /api/decision` | Queue scans and comparisons, add photos, or save decisions. These actions use the existing JSON or image-upload routes. |
| `GET /api/queue`, `GET /api/approved`, `GET /api/duplicates` | Load a view when opened or when the corresponding catalog state changes. |

The first SSE message includes the full `pipeline` and `match` state. Later
messages contain only the section that changed. Idle connections receive
SSE comments as keepalives. Browser `EventSource` reconnects automatically
and receives a fresh snapshot, including the watcher's recent activity.
Opening the stream subscribes to work already owned by the watcher.

## Code map

| Responsibility | File |
| --- | --- |
| Detect changes and own the background worker | [workflow/service.py](../photosakshi/workflow/service.py) |
| Orchestrate and checkpoint stages | [workflow/graph.py](../photosakshi/workflow/graph.py) |
| Read description notifications and draft SEO | [agents/seo/worker.py](../photosakshi/agents/seo/worker.py) |
| Wake subscribers on pipeline and match changes | [workflow/updates.py](../photosakshi/workflow/updates.py) |
| Push state changes to the browser | [web/stream.py](../photosakshi/web/stream.py) |
| Serve concurrent commands and SSE connections | [web/server.py](../photosakshi/web/server.py) |
| Subscribe and apply state in the existing UI | [web/assets/live.js](../photosakshi/web/assets/live.js) |

To inspect the stream locally, run `curl -N http://127.0.0.1:8766/api/events`
while the watcher is running. Open a second terminal or the dashboard to queue
work while the connection stays open. The background watcher continues after
you close either subscriber.

## Reading percentages in the dashboard

Workflow percentages measure the output available at each stage. Scan reports
the proportion of readable files. Grouping reports the files outside unresolved
copy pairs. Evidence and labelling report groups with clues and suggestions.
Visual analysis and SEO report files with estimates and drafts. Human review
tracks completed reviews. The percentages describe coverage and review progress.

Photo details also show Qwen's own confidence for light, time of day, and season
when the model has supplied those scores. Review those estimates alongside the
visible clues. Confidence is model-reported and has no calibration against a
verified dataset. The light and dark theme choice is saved in the browser.
