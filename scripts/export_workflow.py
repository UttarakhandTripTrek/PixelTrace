"""Build a portable PixelTrace page for publishing with GitHub Pages."""

import argparse
from pathlib import Path
from shutil import copyfile
from zipfile import ZIP_DEFLATED, ZipFile


def export(output):
    assets = Path(__file__).resolve().parents[1] / "photosakshi" / "web" / "assets"
    media = ("pipeline.webp", "grouping.webp", "review.webp", "demo.mp4")
    files = {"index.html": assets / "workflow.html"}
    files.update({f"product/{name}": assets / "product" / name for name in media})
    for source in files.values():
        if not source.is_file():
            raise FileNotFoundError(source)

    output.mkdir(parents=True, exist_ok=True)
    (output / "product").mkdir(exist_ok=True)
    for name, source in files.items():
        copyfile(source, output / name)
    (output / ".nojekyll").touch()

    archive = output.with_suffix(".zip")
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as release:
        for name in (*files, ".nojekyll"):
            release.write(output / name, name)
    return archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dist/pixeltrace-pages"))
    args = parser.parse_args()
    print(export(args.output).resolve())
