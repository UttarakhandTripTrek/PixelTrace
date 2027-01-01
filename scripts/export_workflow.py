"""Build a portable PixelTrace page for publishing with GitHub Pages."""

import argparse
from pathlib import Path
import re
from shutil import copyfile
from zipfile import ZIP_DEFLATED, ZipFile


def export(output, repository=None):
    assets = Path(__file__).resolve().parents[1] / "pixeltrace" / "web" / "assets"
    media = [f"{name}{theme}.{kind}" for name, kind in (("pipeline", "webp"), ("grouping", "webp"), ("review", "webp"), ("demo", "mp4"))
             for theme in ("", "-light")]
    files = {"index.html": assets / "workflow.html", "workflow.js": assets / "workflow.js"}
    files.update({f"product/{name}": assets / "product" / name for name in media})
    for source in files.values():
        if not source.is_file():
            raise FileNotFoundError(source)

    output.mkdir(parents=True, exist_ok=True)
    (output / "product").mkdir(exist_ok=True)
    for name, source in files.items():
        copyfile(source, output / name)
    page = output / "index.html"
    # Links into the running app would lead nowhere on a website.
    page.write_text(re.sub(r"<!-- app -->.*?<!-- /app -->", "", page.read_text(encoding="utf-8"), flags=re.S), encoding="utf-8")
    if repository:
        # On the website, the header and the install steps lead to the project on GitHub.
        address = f"https://github.com/{repository}"
        text = page.read_text(encoding="utf-8")
        for mark, replacement in (
                ("<!-- dashboard-link -->", f'<a class="nav-dashboard" href="{address}">GitHub</a>'),
                ("<!-- clone -->", f"git clone {address}.git\ncd {repository.split('/')[1]}\n"),
                ("Run from the downloaded project directory on", "You need")):
            if mark not in text:
                raise ValueError(f"the page has no {mark}")
            text = text.replace(mark, replacement)
        text = text.replace("You need macOS or Linux with", "You need macOS or Linux, and")
        page.write_text(text, encoding="utf-8")
    (output / ".nojekyll").touch()

    archive = output.with_suffix(".zip")
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as release:
        for name in (*files, ".nojekyll"):
            release.write(output / name, name)
    return archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dist/pixeltrace-pages"))
    parser.add_argument("--repository", help="owner/name on GitHub, for the links on the page")
    args = parser.parse_args()
    print(export(args.output, args.repository).resolve())
