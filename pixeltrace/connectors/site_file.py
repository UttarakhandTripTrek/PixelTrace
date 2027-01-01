"""The PixelTrace site file: one JSON format for what any website knows about its photos.

docs/site-file.md explains it for people who write a connector.
"""

from collections import defaultdict
from difflib import get_close_matches
import json
from pathlib import PurePosixPath
import re
from typing import Literal, Optional, Union
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

FORMAT = "pixeltrace-site"
VERSION = 1
SHOWN_ERRORS = 10
DATE = re.compile(r"\d{4}-\d\d-\d\d(?:[ T]\d\d:\d\d(?::\d\d)?(?:\.\d+)?(?:Z|[+-]\d\d:?\d\d)?)?")


def relative_path(value):
    path = PurePosixPath(value.strip())
    if not value.strip() or path.is_absolute() or path == PurePosixPath(".") or ".." in path.parts or "\\" in value:
        raise ValueError("write a path inside the photo folder, such as 2024/05/lake.jpg")
    return path.as_posix()


def web_address(value):
    parts = urlsplit(value)
    if value and (parts.scheme not in ("http", "https") or not parts.netloc):
        raise ValueError("write a full web address that starts with https:// or http://")
    return value


def date(value):
    if value and not DATE.fullmatch(value):
        raise ValueError("write a date such as 2024-05-31 or 2024-05-31 17:45")
    return value


class Part(BaseModel):
    model_config = ConfigDict(extra="forbid", coerce_numbers_to_str=True)


class Site(Part):
    name: str = ""
    url: str = ""
    connector: str = Field("", description="What made this file, such as wordpress")

    _url = field_validator("url")(web_address)


class Page(Part):
    id: str = Field(min_length=1, description="Any text that is unique in this file. Photos refer to it")
    title: str = ""
    url: str = ""
    slug: str = ""
    summary: str = Field("", description="Short description of the page, such as its meta description")
    keywords: list[str] = []
    categories: list[str] = []

    _url = field_validator("url")(web_address)


class Use(Part):
    """One place where a page shows the photo."""

    page: str = Field(description="The id of the page")
    alt_text: str = ""
    caption: str = ""
    nearby_text: str = Field("", description="Text just before the photo")
    image_url: str = ""


class Camera(Part):
    """Camera data that the website kept. Data in the photo itself is used first."""

    taken: str = ""
    model: str = ""
    shutter_speed: Optional[float] = Field(None, ge=0, description="Seconds, such as 0.005")
    aperture: Optional[float] = Field(None, ge=0)
    iso: Optional[float] = Field(None, ge=0)
    focal_length: Optional[float] = Field(None, ge=0, description="Millimetres")
    photographer: str = ""

    _taken = field_validator("taken")(date)


class Photo(Part):
    """A photo needs a file or a url. Everything else is optional."""

    id: str = Field("", description="The id on the website. It is repeated in the export")
    file: str = Field("", description="Path inside the photo folder")
    url: str = Field("", description="Web address. Used to find the photo when there is no file")
    sizes: list[str] = Field([], description="Smaller or bigger versions that the website made, as paths like file")
    original_file: str = Field("", description="The untouched upload, when the website shows a reduced version as file")
    title: str = ""
    alt_text: str = ""
    caption: str = ""
    description: str = ""
    uploaded: str = ""
    uploaded_for: str = Field("", description="The id of the page that the photo was uploaded for")
    used_on: list[Use] = []
    camera: Optional[Camera] = None
    extra: dict[str, Union[str, int, float, bool, None]] = Field({}, description="Any other detail, by name")

    _url = field_validator("url")(web_address)
    _uploaded = field_validator("uploaded")(date)

    @field_validator("file", "original_file")
    @classmethod
    def _file(cls, value):
        return relative_path(value) if value else value

    @field_validator("sizes")
    @classmethod
    def _sizes(cls, value):
        return [relative_path(size) for size in value]

    @model_validator(mode="after")
    def _findable(self):
        if not self.file and not self.url:
            raise ValueError("needs a file or a url, so that PixelTrace can find the photo")
        return self


class SiteFile(Part):
    format: Literal["pixeltrace-site"]
    version: Literal[1]
    site: Site = Site()
    pages: list[Page] = []
    photos: list[Photo] = Field(min_length=1)


def fields_at(location):
    """The names that are allowed where an unknown one was found."""
    model = SiteFile
    for part in location:
        if isinstance(part, int):
            continue
        model = {"site": Site, "pages": Page, "photos": Photo, "used_on": Use, "camera": Camera}.get(part, model)
    return list(model.model_fields)


def readable(error, data):
    """One validation error as: where it is, what is wrong, and what to write."""
    location = list(error["loc"])
    kind = error["type"]
    where = []
    for index, part in enumerate(location):
        if isinstance(part, int) and where:
            where[-1] += f" number {part + 1}"
            if index == 1 and location[0] in ("photos", "pages"):
                entry = data[location[0]][part]
                name = (entry.get("file") or entry.get("url") or entry.get("id")) if isinstance(entry, dict) else ""
                where[-1] += f" ({name})" if name else ""
        else:
            where.append(str(part))
    place = ", ".join(where) or "The file"
    if kind == "extra_forbidden":
        wrong, allowed = str(location[-1]), fields_at(location[:-1])
        close = get_close_matches(wrong, allowed, n=1) or [field for field in allowed if field.startswith(wrong)]
        hint = f'Did you mean "{close[0]}"?' if close else (
            'Put details that the format does not know under "extra".' if location[0] == "photos" and len(location) == 3
            else f"Allowed here: {', '.join(fields_at(location[:-1]))}.")
        return f"{place}: PixelTrace does not know this field. {hint}"
    if kind == "missing":
        return f"{place}: this field is missing."
    if location == ["format"]:
        return f'format: write "{FORMAT}".'
    if location == ["version"]:
        return f"version: this PixelTrace reads version {VERSION}."
    return f"{place}: {error['msg'].removeprefix('Value error, ')}."


def parse_site(text, name="The site file"):
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"{name} is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise ValueError(f'{name} must start with {{ and hold "format", "version" and "photos".')
    problems = []
    try:
        site = SiteFile.model_validate(data)
    except ValidationError as exc:
        problems = [readable(error, data) for error in exc.errors()]
    else:
        known = set()
        for index, page in enumerate(site.pages, 1):
            if page.id in known:
                problems.append(f'pages number {index}: the id "{page.id}" is used twice.')
            known.add(page.id)
        for index, photo in enumerate(site.photos, 1):
            for page in [photo.uploaded_for, *(use.page for use in photo.used_on)]:
                if page and page not in known:
                    problems.append(f'photos number {index} ({photo.file or photo.url}): no page has the id "{page}".')
    if problems:
        more = len(problems) - SHOWN_ERRORS
        raise ValueError(f"{name} has {len(problems)} problem{'' if len(problems) == 1 else 's'}:\n- "
                         + "\n- ".join(problems[:SHOWN_ERRORS]) + (f"\n- and {more} more" if more > 0 else ""))
    return site


def load_site(path, name=None):
    name = name or path.name
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError(f"{name} is not saved as UTF-8 text.") from None
    return parse_site(text, name)


def url_path(url):
    return unquote(urlsplit(url).path).strip("/")


def read_site(path):
    """Photos of a site file, by every path that can name them, and how many there are."""
    site = load_site(path)
    return index_site(site), len(site.photos)


def index_site(site):
    pages = {page.id: page for page in site.pages}
    index = defaultdict(dict)
    for number, photo in enumerate(site.photos, 1):
        record = site_record(photo, pages, number)
        for known in {record["path"], *record["sizes"], *([photo.original_file] if photo.original_file else [])}:
            index[known][record["id"]] = record
            if not photo.file:
                # Only the web address is known, so any folder that ends like it can hold the photo.
                parts = known.split("/")
                for start in range(1, len(parts)):
                    index["/".join(parts[start:])][record["id"]] = record
    return index


def page_record(page):
    return {"source_page": page.url or page.slug or page.id, "title": page.title, "terms": page.categories,
            "slug": page.slug, "focus": ", ".join(page.keywords), "summary": page.summary}


def site_record(photo, pages, number):
    usages = []
    for use in photo.used_on:
        page = page_record(pages[use.page])
        usages.append({"source_page": page["source_page"], "title": page["title"], "terms": page["terms"],
                       **({"focus": page["focus"]} if page["focus"] else {}), "site_alt_text": use.alt_text,
                       "image_url": use.image_url, "context": use.nearby_text, "caption": use.caption})
    return {
        "id": int(photo.id) if photo.id.isascii() and photo.id.isdecimal() else photo.id or f"photo-{number}",
        "path": photo.file or url_path(photo.url), "url": photo.url, "title": photo.title, "alt_text": photo.alt_text,
        "caption": photo.caption, "description": photo.description, "sizes": photo.sizes,
        "original_file": photo.original_file, "uploaded_at": photo.uploaded,
        "uploaded_to": page_record(pages[photo.uploaded_for]) if photo.uploaded_for else None,
        "camera": photo.camera.model_dump(exclude_none=True) if photo.camera else {}, "extra": photo.extra,
        "usages": usages,
    }


def inside_media(record, relative, uploads):
    """The same record with its paths as seen from the photo folder."""
    paths = [record["path"], *record.get("sizes", ()), *filter(None, [record.get("original_file")])]
    prefix = uploads
    if relative not in {path.removeprefix(uploads) for path in paths}:
        known = next((path for path in paths if path.endswith("/" + relative)), relative)
        prefix = known[:len(known) - len(relative)]
    found = {**record, "path": record["path"].removeprefix(prefix)}
    if "sizes" in record:
        found["sizes"] = [path.removeprefix(prefix) for path in record["sizes"]]
        found["original_file"] = record["original_file"].removeprefix(prefix)
    return found
