# PixelTrace

Local workspace for reviewing photo archives: finds duplicates, correlates WordPress/CSV metadata, suggests places, drafts descriptions/SEO, and records approvals in SQLite. Original files stay in place.

![PixelTrace pipeline dashboard](photosakshi/web/assets/product/pipeline.webp)

---

## How It Works

```mermaid
flowchart LR
    A["Local folder (symlinked)<br/>or http/https URL (downloaded)"] --> B[Scan & Inventory]
    W["Optional Metadata<br/>wp_export (.sql/.xml) · sources.csv"] --> B
    B --> C[Group Copies]
    C -->|Single photo| D[Evidence & Places]
    C -->|Duplicate group| H[Pick Main Photo]
    H --> D
    D --> E["Optional: Qwen Description & SEO"]
    E --> F[Human Review Dashboard]
    F --> G[SQLite Catalog & Export]
```

- **Local folders**: symlinked into `media` (no copying/uploading—safe for 50K+ photos).
- **Remote URLs (`http://` / `https://`)**: downloaded into `media`.
- **Metadata optional**: if `wp_export` or `sources.csv` is present, PixelTrace attaches tags, captions, alt text, and post usages. If absent, it scans the image files alone.

---

## Quick Start

### 1. Install
```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[events]'
```

### 2. Choose how to run

| Mode | Command | Best for |
| --- | --- | --- |
| **Live server + watcher (recommended)** | `pixeltrace watch --config pixeltrace.yaml` | Always-on dashboard + folder watcher (`http://127.0.0.1:8766/`) |
| **Demo with local Qwen models** | `pixeltrace watch --config pixeltrace-models.yaml` | Descriptions & SEO via Ollama |
| **One-shot CLI + review UI** | `pixeltrace pipeline --media photos --limit 500 && pixeltrace review` | Batch run without file watcher |

Use `--no-browser` with `pixeltrace watch` to start only the server.

### 3. Enable Ollama models (optional)
```sh
ollama pull qwen3-vl:4b-instruct
ollama pull qwen3-vl:4b
```

---

## Configuration (`pixeltrace.yaml`)

```yaml
media: /path/to/your/photos          # Folder to scan (or keep `photos` and symlink folders in UI)
db: .pixeltrace/local-catalog.db
checkpoint: .pixeltrace/local-checkpoints.db
port: 8766
mode: rules                          # `rules` (no LLM) or model mode
content:
  enabled: false                     # true when using Ollama
# Optional metadata:
wp_export: /path/to/wordpress.sql    # .sql, .sql.gz, or WXR .xml
wp_prefix: wp_                       # Only if your WordPress table prefix differs
sources_csv: /path/to/sources.csv    # Optional CSV manifest
```

---

## WordPress Correlation

PixelTrace parses standard MySQL dumps (`.sql` / `.sql.gz`) directly without executing SQL. It correlates images by relative path under `/wp-content/uploads/`.

- **Required tables**: `posts`, `postmeta`, `terms`, `term_taxonomy`, `term_relationships`
- **Postmeta keys used**: `_wp_attached_file`, `_wp_attachment_metadata`, `_wp_attachment_image_alt`, `_thumbnail_id`

Export only what PixelTrace needs:
```sh
mysqldump -u user -p database_name \
  wp_posts wp_postmeta wp_terms wp_term_taxonomy wp_term_relationships \
  > wordpress.sql
```

### Alternative: `sources.csv`
If you don't have a SQL dump, place a CSV at `photos/sources.csv` (or set `sources_csv`):
```csv
filename,source_page,image_url,site_alt_text
hike/photo.jpg,https://example.com/post,https://example.com/wp-content/uploads/hike/photo.jpg,Ridge view
```

---

## Code Layout

```mermaid
flowchart TD
    UI[photosakshi/web] --> WF[photosakshi/workflow]
    UI --> IN[photosakshi/intake]
    WF --> AG[photosakshi/agents]
    AG --> ST[photosakshi/storage]
    AG --> RP[photosakshi/reporting]
```

- `photosakshi/intake/` — Symlink local folders & download HTTP(S) URLs.
- `photosakshi/agents/` — Inventory, WordPress/CSV correlation, grouping, evidence, labelling, description, SEO.
- `photosakshi/workflow/` — Folder watcher, LangGraph orchestration, SQLite checkpoints.
- `photosakshi/web/` — Local HTTP server, dashboard, review APIs.
- `photosakshi/storage/` — SQLite schemas and transactions.
- `photosakshi/reporting/` — Exports and evaluation.

---

## Tests & Checks

```sh
python -m unittest discover -s tests -v
```
