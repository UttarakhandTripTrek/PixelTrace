# PixelTrace

PixelTrace tidies the photos of a website on your own computer, with local AI models and no paid API. It finds copies and sizes of the same photo, collects what your website and the camera know, drafts missing names, alt text, captions and tags, and lets you approve the result. Your original files stay as they are.

![Live workflow with seven agents](pixeltrace/web/assets/product/pipeline-light.webp)

## What it does

1. **Add photos**: choose a folder. Nothing is uploaded to a cloud.
2. **Sort copies**: all sizes and copies become one main photo with the best name, text and camera data. You approve or reject it.
3. **Confirm details**: check the place, name, alt text and caption. The local AI drafts what is missing.
4. **Export**: get JSON or CSV with one record for each photo, or one line for each size.

Seven agents do the work in between: Inventory, Website match, Grouping, Evidence, Labelling, Description and SEO. The live workflow shows what each one is doing.

## Start

You need Python 3.9 or later on macOS or Linux.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[events]'
pixeltrace watch                              # opens a small demo
```

For your own photos:

```sh
cp pixeltrace.example.yaml pixeltrace.yaml    # set `media` to your photo folder
pixeltrace doctor                             # checks everything, and says what to fix
pixeltrace watch
```

### Local AI (optional)

Without AI, PixelTrace still sorts copies and reads website data, file names and camera data. To draft missing text, install [Ollama](https://ollama.com/download), get the models, and set `mode: agent` and `content: enabled: true` in `pixeltrace.yaml`.

```sh
ollama pull qwen3-vl:4b-instruct
ollama pull qwen3-vl:4b
```

DINOv2 finds photos that only look alike. It is optional too, and "How it works" in the dashboard explains how to add it.

## Connect your website

Open **Connectors** in the dashboard and choose one of these. PixelTrace shows how many of your photos the data knows before it uses it.

| Source | What you need |
| --- | --- |
| WordPress | The address of the site, a database export (`.sql`, `.sql.gz`) or the export file (`.xml`) |
| Table | A CSV file. The page offers one that already lists your photos |
| Any other CMS | A JSON file in the [PixelTrace format](docs/site-file.md) |

Is your CMS missing? [docs/site-file.md](docs/site-file.md) shows how to add a connector, and [CONTRIBUTING.md](CONTRIBUTING.md) how to share it.

A WordPress export needs only these tables. Leave the others out, because they can hold private data:

```sh
mysqldump -u user -p database_name \
  wp_posts wp_postmeta wp_terms wp_term_taxonomy wp_term_relationships > wordpress.sql
```

## Your places

PixelTrace suggests places only from your own list. [docs/places.md](docs/places.md) shows how to write one, and [places/himalaya.yaml](places/himalaya.yaml) is a full example.

## Privacy

Photos, website data and AI models stay on your computer. Two functions use the internet, and only when you choose them: reading a website from its address or adding a photo from a link, and place names for photos with GPS (`geocoding`), which sends the rounded position to OpenStreetMap.

## Commands

| Command | Purpose |
| --- | --- |
| `pixeltrace watch` | Dashboard that watches the photo folder |
| `pixeltrace doctor` | Check the setup |
| `pixeltrace check site.json` | Check a PixelTrace file |
| `pixeltrace connect wordpress dump.sql site.json` | Turn an export into a PixelTrace file (also `connect csv`) |
| `pixeltrace pipeline --media photos` and `pixeltrace review` | One run without the watcher |

`watch`, `doctor` and `match` use `pixeltrace.yaml`, or else the demo settings. Choose another file with `--config`.

## Code

- `pixeltrace/connectors/`: the site file format and the connectors that make it
- `pixeltrace/agents/`: the agents, from inventory to SEO
- `pixeltrace/workflow/`: folder watcher and LangGraph workflow with checkpoints
- `pixeltrace/web/`: local server and dashboard
- `pixeltrace/storage/`, `pixeltrace/reporting/`: SQLite catalog, exports and evaluation

[docs/architecture.md](docs/architecture.md) explains how they work together. Run the tests with:

```sh
python -m unittest discover -s tests
```

`python scripts/export_workflow.py` builds the website, and GitHub publishes it from `main` (Settings > Pages > Source: GitHub Actions). `python scripts/make_release.py ../pixeltrace-release` copies the project to a new folder without your settings and the git history.

## Licence

[MIT](LICENSE). The DINOv2 and Qwen models have their own licences. The pictures in the screenshots are public domain or CC0 images from [scikit-image](https://scikit-image.org/docs/stable/api/skimage.data.html).
