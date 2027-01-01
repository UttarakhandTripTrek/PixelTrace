"""Copy the project to a new folder for publishing, without your settings, your catalog or the old history."""

import argparse
from pathlib import Path
import re
from shutil import copy2
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = re.compile(r"(^|/)(\.idea/|\.DS_Store$)|^pixeltrace\.yaml$")
# Folders of a person's computer, which settings and logs can contain.
HOME = re.compile(rb"/(?:Users|home)/(?!you\b|user\b)[\w.-]+/")


def files():
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                            capture_output=True, check=True).stdout.decode().split("\0")
    return sorted({name for name in listed if name and (ROOT / name).is_file() and not PRIVATE.search(name)})


def release(output, words=()):
    output = output.resolve()
    if output.exists():
        raise SystemExit(f"{output} already exists. Choose a new folder.")
    if output.is_relative_to(ROOT):
        raise SystemExit("Choose a folder outside the project.")
    found = []
    for name in files():
        content = (ROOT / name).read_bytes()
        found += [f"{name}: {match.group().decode()}" for match in HOME.finditer(content)]
        found += [f"{name}: {word}" for word in words if word.lower().encode() in content.lower()]
    if found:
        raise SystemExit("Nothing was copied, because these files hold private details:\n- " + "\n- ".join(found))
    for name in files():
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        copy2(ROOT / name, target)
    print(f"{len(files())} files copied to {output}. It has no git history yet: run `git init` there to start one.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--without", nargs="*", default=[], metavar="WORD",
                        help="stop when a file holds one of these words, such as your name or your website")
    args = parser.parse_args()
    release(args.output, args.without)
