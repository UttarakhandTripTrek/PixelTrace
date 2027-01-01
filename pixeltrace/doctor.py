"""Check the setup, and say what to do about each problem."""

from importlib.util import find_spec
from pathlib import Path
import socket

OK, NOTE, PROBLEM = "✓", "○", "✗"


def check_setup(config):
    """Lines of (state, what was checked, what to do)."""
    yield from packages()
    if not config.is_file():
        yield PROBLEM, f"{config} does not exist", "Copy pixeltrace.example.yaml to pixeltrace.yaml and set `media` to your photo folder."
        return
    from .configuration.settings import read_config
    try:
        settings = read_config(config)
    except Exception as exc:
        # YAML and pydantic have their own errors, and each of them names the line or the setting.
        yield PROBLEM, f"{config} has a mistake", str(exc)
        return
    yield OK, f"Settings: {config}", ""
    yield from photos(settings)
    yield from inputs(settings)
    yield from models(settings)
    yield from dino(settings)
    with socket.socket() as probe:
        busy = settings.port and probe.connect_ex(("127.0.0.1", settings.port)) == 0
    yield ((NOTE, f"Port {settings.port} is in use", "PixelTrace may already be running. If not, set another `port`.") if busy
           else (OK, f"Port {settings.port} is free", ""))


def packages():
    missing = [name for name in ("langgraph", "watchfiles") if find_spec(name) is None]
    yield ((PROBLEM, f"Missing Python packages: {', '.join(missing)}", "python -m pip install -e '.[events]'") if missing
           else (OK, "Python packages", ""))


def photos(settings):
    if not settings.media.is_dir():
        yield PROBLEM, f"The photo folder does not exist: {settings.media}", "Set `media` to the folder with your photos."
        return
    from .intake.sources import paths_in
    try:
        count = len(paths_in(settings.media))
    except OSError as exc:
        yield PROBLEM, "The photo folder can't be read", str(exc)
        return
    yield ((OK, f"{count:,} photos in {settings.media}", "") if count
           else (NOTE, f"No photos in {settings.media} yet", "Add some there, or on the Add photos page."))


def inputs(settings):
    from .configuration.settings import INPUT_PATHS
    for name in INPUT_PATHS:
        path = getattr(settings, name)
        if path is not None and name != "dino_model":
            yield (OK, f"{name}: {path.name}", "") if path.exists() else (
                PROBLEM, f"{name}: {path} does not exist", "Correct the path, or remove the line.")
    if settings.site_data and settings.site_data.is_file():
        from .connectors.site_file import load_site
        try:
            load_site(settings.site_data)
        except ValueError as exc:
            yield PROBLEM, "site_data can't be used", str(exc)
    if settings.places is None:
        yield NOTE, "No places list", "PixelTrace suggests places only from a list. docs/places.md shows how to write one."


def models(settings):
    needed = ([settings.model, settings.vision_model] if settings.mode == "agent" else [])
    needed += [settings.vision_model, settings.content.seo_model] if settings.content.enabled else []
    if not needed:
        yield NOTE, "The local AI is switched off", "To use it, set `mode: agent` and `content: enabled: true`."
        return
    from .agents.labelling.ollama import Ollama
    try:
        found = Ollama(settings.ollama.model_dump()).models()
    except (OSError, ValueError):
        yield PROBLEM, "Ollama does not answer", "Start Ollama, or get it from https://ollama.com/download"
        return
    for name in dict.fromkeys(needed):
        full = name if ":" in name else f"{name}:latest"
        yield (OK, f"AI model {name}", "") if full in found else (PROBLEM, f"AI model {name} is missing", f"ollama pull {name}")


def dino(settings):
    if settings.dino_model is None:
        yield NOTE, "DINOv2 is off", "Optional. It finds photos that look alike."
        return
    if find_spec("torch") is None:
        yield PROBLEM, "DINOv2 needs PyTorch", "python -m pip install -e '.[dino]'"
        return
    from .agents.grouping.vision import open_dino
    _, problem = open_dino(settings.dino_model)
    yield (PROBLEM, "DINOv2", problem) if problem else (OK, "DINOv2", "")


def report(config):
    """The checklist as text, and whether PixelTrace can run as configured."""
    lines, ready = [], True
    for state, text, advice in check_setup(Path(config)):
        lines.append(f"{state} {text}")
        lines += [f"    {line}" for line in advice.splitlines()]
        ready &= state != PROBLEM
    lines.append("\nReady. Start with: pixeltrace watch" if ready else "\nFix the lines with ✗, then run this again.")
    return "\n".join(lines) + "\n", ready
