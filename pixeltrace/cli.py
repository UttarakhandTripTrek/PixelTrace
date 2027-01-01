import argparse
import csv
import json
from pathlib import Path
import sqlite3
import sys
import time
from xml.etree.ElementTree import ParseError

from .agents.inventory import inventory


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def add_command(commands, name, description):
    parser = commands.add_parser(name, help=description)
    parser.add_argument("--db", type=Path, default=Path("catalog.db"),
                        help="SQLite catalog outside the media folder (default: catalog.db)")
    parser.add_argument("--limit", type=positive_int, help="process at most this many items")
    return parser


def media_flags(parser):
    parser.add_argument("--media", type=Path, required=True, help="read-only media folder")
    parser.add_argument("--site-data", type=Path, help="PixelTrace site file (JSON), see docs/site-file.md")
    parser.add_argument("--wp-export", type=Path, help="WordPress WXR XML, SQL, or gzipped SQL export")
    parser.add_argument("--wp-prefix", help="WordPress table prefix for SQL with multiple sites")
    parser.add_argument("--sources-csv", type=Path, help="sample photo provenance manifest")


def label_flags(parser):
    parser.add_argument("--mode", choices=("filename", "rules", "agent"), default="rules")
    parser.add_argument("--model", default="gpt-oss:20b", help="local Ollama agent model")
    parser.add_argument("--vision-model", default="qwen3-vl:4b-instruct", help="local Ollama vision model")
    parser.add_argument("--reference-csv", type=Path, help="owner-verified photo references for the agent")
    parser.add_argument("--reference-media", type=Path, help="reference image root (defaults to manifest folder)")
    parser.add_argument("--exclude-reference-trip", action="append", default=[],
                        help="trip ID to exclude from search; repeat for multiple trips")
    parser.add_argument("--require-models", action="store_true", help="fail if the local agent cannot run")


def main():
    parser = argparse.ArgumentParser(prog="pixeltrace")
    commands = parser.add_subparsers(dest="command", required=True)
    media_flags(add_command(commands, "scan", "inventory a local photo archive"))
    group = add_command(commands, "group", "find originals, copies and unsure matches")
    group.add_argument("--dino-model", type=Path, help="local DINOv2 encoder from scripts/prepare_dino.py")
    ev = add_command(commands, "evidence", "pool clues from all members of each group")
    ev.add_argument("--places", type=Path, help="your places list, see docs/places.md")
    labelling = add_command(commands, "label", "create evidence-linked suggestions")
    label_flags(labelling)
    labelling.add_argument("--dino-model", type=Path, help="local DINOv2 encoder from scripts/prepare_dino.py")
    pipeline = add_command(commands, "pipeline", "run scan, grouping, evidence and labelling")
    media_flags(pipeline)
    label_flags(pipeline)
    pipeline.add_argument("--places", type=Path)
    pipeline.add_argument("--dino-model", type=Path)
    watch = commands.add_parser("watch", help="run the event-driven LangGraph dashboard")
    watch.add_argument("--config", type=Path, help="default: pixeltrace.yaml, or else demo.yaml")
    watch.add_argument("--no-browser", action="store_true")
    match = commands.add_parser("match", help="compare incoming photos with the configured archive")
    match.add_argument("--config", type=Path, help="default: pixeltrace.yaml, or else demo.yaml")
    match.add_argument("--source", required=True, help="photo folder, image file, or direct image URL")
    review = add_command(commands, "review", "open the loopback review page")
    review.add_argument("--port", type=int, default=8765)
    review.add_argument("--no-browser", action="store_true")
    review.add_argument("--checks", type=Path, help="owner-supplied known-wrong review checks")
    export = add_command(commands, "export", "export human-approved records")
    export.add_argument("--format", choices=("json", "csv"), default="json")
    export.add_argument("--public", action="store_true", help="only records cleared for public release")
    export.add_argument("--images-dir", type=Path, help="stage EXIF-free images for cleared public records")
    export.add_argument("--output", type=Path, help="write to a new file instead of stdout")
    evaluation = add_command(commands, "eval", "score a frozen owner-verified evaluation manifest")
    evaluation.add_argument("--suite", choices=("e1", "e2", "e3", "e4", "e5"), required=True)
    evaluation.add_argument("--dataset", type=Path)
    evaluation.add_argument("--vision-model", default="qwen3-vl:4b-instruct")
    evaluation.add_argument("--output", type=Path, help="also write a new JSON report")
    connect = commands.add_parser("connect", help="turn the export of a website into a PixelTrace site file")
    connect.add_argument("connector", choices=("wordpress", "csv"))
    connect.add_argument("source", type=Path, help="WordPress .sql, .sql.gz or WXR .xml export, or a .csv table")
    connect.add_argument("output", type=Path, help="new site file (.json)")
    connect.add_argument("--wp-prefix", help="WordPress table prefix for SQL with multiple sites")
    check = commands.add_parser("check", help="check a PixelTrace site file")
    check.add_argument("site_file", type=Path)
    doctor = commands.add_parser("doctor", help="check the setup and say what to fix")
    doctor.add_argument("--config", type=Path, help="default: pixeltrace.yaml, or else demo.yaml")
    args = parser.parse_args()
    if args.command == "doctor":
        from .doctor import report
        text, ready = report(args.config or default_config())
        print(text, end="")
        return 0 if ready else 1
    try:
        result = execute(args)
    except (OSError, ValueError, TypeError, KeyError, csv.Error, sqlite3.Error, ParseError) as exc:
        print(f"pixeltrace {args.command}: {exc}", file=sys.stderr)
        return 1
    if isinstance(result, str):
        print(result, end="")
    elif result is not None:
        print(json.dumps(result, indent=2, ensure_ascii=True))
    return 0


def default_config():
    """Your own settings win over the demo that comes with PixelTrace."""
    own = Path("pixeltrace.yaml")
    return own if own.is_file() else Path("demo.yaml")


def execute(args, observer=None):
    from .storage.catalog import access, record_run
    command = args.command
    report = {}
    if command == "connect":
        from .connectors.registry import site_text
        text, site = site_text(args.source, args.connector, args.wp_prefix, args.output.name)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(text)
        return {"site_file": str(args.output), "photos": len(site.photos), "pages": len(site.pages)}
    if command == "check":
        from .connectors.site_file import load_site
        site = load_site(args.site_file)
        return {"site_file": str(args.site_file), "ok": True, "photos": len(site.photos), "pages": len(site.pages)}
    if command == "match":
        from .configuration.settings import read_config
        from .intake.matcher import match_source
        return match_source(args.source, read_config(args.config or default_config()))
    if command == "watch":
        try:
            from .configuration.settings import read_config
            from .workflow.service import serve_watch
        except ModuleNotFoundError as exc:
            raise ValueError("install the event workflow with python -m pip install -e '.[events]'") from exc
        config = args.config or default_config()
        settings = read_config(config)
        print(f"PixelTrace uses {config} and the photos in {settings.media}", flush=True)
        serve_watch(settings, execute, open_browser=not args.no_browser)
        return None

    def started(stage):
        if observer:
            observer(stage, "started")
        return time.monotonic()

    def progress(stage):
        return (lambda **details: observer(stage, "processing", **details)) if observer else None

    def complete(db, stage, start):
        record_run(db, stage, int((time.monotonic() - start) * 1000), report[stage])
        if observer:
            observer(stage, "completed", report=report[stage])

    if command in ("scan", "pipeline"):
        start = started("scan")
        report["scan"] = inventory(args.media, args.db, limit=args.limit,
                                   site_data=getattr(args, "site_data", None), wp_export=args.wp_export, sources_csv=args.sources_csv,
                                   wp_prefix=args.wp_prefix, progress=progress("scan"))
        with access(args.db) as db:
            complete(db, "scan", start)
        if command == "scan":
            return report["scan"]
    if command == "review":
        from .web.server import serve
        serve(args.db, args.port, args.limit or 100, not args.no_browser, args.checks)
        return None
    if command in ("describe", "seo"):
        from .agents.description.worker import describe
        from .agents.seo.worker import refine
        from .storage.catalog import read_catalog
        from .storage.content import write_content

        worker = describe if command == "describe" else refine
        start = started(command)
        with read_catalog(args.db) as db:
            report[command] = worker(db, args.db, args.vision_model, args.content, args.ollama,
                                     progress(command), handoff=args.handoff,
                                     stop=getattr(args, "stop", None))
        with write_content(args.db) as db:
            complete(db, command, start)
        return report[command]
    with access(args.db) as db:
        if command in ("group", "pipeline"):
            from .agents.grouping import grouped
            start = started("group")
            report["group"] = grouped(db, args.limit, args.dino_model, progress("group"),
                                      matching=getattr(args, "matching", None))
            complete(db, "group", start)
        if command in ("evidence", "pipeline"):
            from .agents.evidence import collect
            start = started("evidence")
            report["evidence"] = collect(db, args.places, args.limit, progress("evidence"),
                                         geocoding=getattr(args, "geocoding", None))
            complete(db, "evidence", start)
        if command in ("label", "pipeline"):
            from .agents.labelling import label
            start = started("label")
            report["label"] = label(
                db, args.mode, args.limit, args.model, args.vision_model, args.dino_model,
                reference_csv=args.reference_csv, reference_media=args.reference_media,
                excluded_trips=args.exclude_reference_trip, require_models=args.require_models,
                progress=progress("label"), ollama=getattr(args, "ollama", None), stop=getattr(args, "stop", None),
            )
            complete(db, "label", start)
        if command == "eval":
            from .reporting.evaluation import evaluate
            return evaluate(db, args.suite, args.dataset, args.limit, args.vision_model, args.output)
        if command == "export":
            from .reporting.exporting import emit_images, export_records, output_path, render_csv
            if args.images_dir and not args.public:
                raise ValueError("--images-dir requires --public")
            destination = output_path(db, args.output) if args.output else None
            records = export_records(db, args.limit, args.public)
            if args.images_dir:
                emit_images(db, records, args.images_dir)
            result = render_csv(records) if args.format == "csv" else records
            if destination:
                with destination.open("x", encoding="utf-8", newline="") as handle:
                    handle.write(result if isinstance(result, str) else json.dumps(result, indent=2) + "\n")
                return {"records": len(records), "output": str(destination)}
            return result
    return report if command == "pipeline" else report[command]
