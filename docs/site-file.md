# The PixelTrace site file

PixelTrace does not need to know your CMS. It reads one JSON file that says what your website knows about each photo. A **connector** is anything that makes this file: a script, a plugin, an export, or you by hand.

```
WordPress export ─ wordpress connector ─┐
Another CMS ─────── your connector ─────┼─▶ site.json ─▶ PixelTrace
By hand ────────────────────────────────┘
```

## Use it

```yaml
# pixeltrace.yaml
site_data: site.json      # use this or wp_export, not both
```

```sh
pixeltrace check site.json                          # says what is wrong, and where
pixeltrace connect wordpress dump.sql site.json     # makes the file from a WordPress export
pixeltrace connect csv photos.csv site.json         # makes the file from a table
```

You can also open **Connectors** in the dashboard, and choose the file or enter its web address there. For a WordPress site, the address of the site is enough, as long as it shares its photo list (`/wp-json/wp/v2/media`).

Start from [site-file.example.json](site-file.example.json).

## The smallest file

```json
{
  "format": "pixeltrace-site",
  "version": 1,
  "photos": [{"file": "2024/05/lake.jpg", "title": "Morning at the lake"}]
}
```

A photo needs a `file` or a `url`. Everything else is optional: leave out what you don't have.

## How a photo is found

- `file` is the path inside the photo folder, with `/` between folders. If the photo folder is part of a folder called `uploads`, such as `uploads/2024`, write the path from `uploads`.
- Without `file`, PixelTrace looks for a photo whose path matches the end of `url`. If several photos in the file could match, it uses none of them.

## Photo fields

| Field | Meaning |
| --- | --- |
| `id` | The id on your website. PixelTrace repeats it in the export, so you can write the result back. |
| `file`, `url` | Where the photo is. At least one is needed. |
| `sizes` | Other sizes that the website made, as paths like `file`. They are grouped with the photo. |
| `original_file` | The untouched upload, if the website shows a reduced version as `file`. |
| `title`, `alt_text`, `caption`, `description` | Text about the photo. HTML is removed. |
| `uploaded` | A date such as `2024-05-31` or `2024-05-31 17:45`. |
| `uploaded_for` | The `id` of the page that the photo was uploaded for. |
| `used_on` | Pages that show the photo: `page` (the page `id`), and if known `alt_text`, `caption`, `nearby_text`, `image_url`. |
| `camera` | `taken`, `model`, `shutter_speed` (seconds), `aperture`, `iso`, `focal_length` (mm), `photographer`. Data in the photo itself is used first. |
| `extra` | Any other details, as names with a text, a number or true/false. They are shown as evidence and given to the local AI. |

## Page fields

`id` (needed, any text that is unique in the file), `title`, `url`, `slug`, `summary`, `keywords`, `categories`.

## Rules for connectors

- Write only photos and the pages that use them. Leave out users, orders and comments.
- Don't invent text. An empty field tells PixelTrace to look elsewhere or to ask the local AI.
- Keep `id` the same each time you make the file.
- Run `pixeltrace check` in your tests. An unknown field is an error, so that a typing mistake can't hide.

## A table instead (CSV)

The `csv` connector reads one line for each photo. The first line names the columns: `file` or `url`, and any of `id`, `title`, `alt_text`, `caption`, `description`, `uploaded`, `taken`, `camera`, `photographer`, `page_url`, `page_title`, `page_keywords`. Every other column becomes an `extra` detail. A photo that is used on several pages can have several lines. The Connectors page offers a table that already lists your photos.

## Add a connector to PixelTrace

1. Write a function that takes the path of the export and returns the data of a site file, such as `pixeltrace/connectors/table.py`.
2. Name it in `pixeltrace/connectors/registry.py` with the file endings that it reads. The `pixeltrace connect` command and the Connectors page check every result with the rules above.
3. Add a card for it in `pixeltrace/web/assets/connectors.js`, its name to `connect` in `pixeltrace/cli.py`, and a test with a small export.
