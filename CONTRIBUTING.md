# Help with PixelTrace

Thank you. The most useful help is a **connector** for a CMS that you know. It turns the export of that CMS into one JSON file, and everything after that already works. [docs/site-file.md](docs/site-file.md) shows the format and the steps.

## Set up

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[events]'
python -m unittest discover -s tests
```

## Before a pull request

- Add a test for what you change. A connector needs a small export with made-up data.
- Never add real database exports, private photos, or photos that you may not share.
- PixelTrace runs on the person's computer. Don't send photos or texts to an online service.
- Keep the steps for people few, and write messages that say what to do.
- The original photo files must never change.

By contributing, you agree that your work is shared under the [MIT licence](LICENSE).
