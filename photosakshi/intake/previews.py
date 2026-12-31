"""Keep metadata-free previews for the active local match job."""

from pathlib import Path
from tempfile import TemporaryDirectory

from ..agents.grouping.vision import image_bytes, load_photo


class MatchPreviews:
    def __init__(self, job_id):
        self.job_id = job_id
        self.directory = TemporaryDirectory(prefix="photosakshi-previews-")
        self.root = Path(self.directory.name)
        self.images = {}

    def add(self, photo):
        key = photo.row["sha256"]
        if key not in self.images:
            try:
                with load_photo(photo.root, photo.row) as image:
                    image.thumbnail((768, 768))
                    data = image_bytes(image)
            except (OSError, ValueError):
                return None
            filename = f"{len(self.images)}.jpg"
            (self.root / filename).write_bytes(data)
            self.images[key] = filename
        return f"/api/match/preview/{self.job_id}/{self.images[key]}"

    def read(self, job_id, filename):
        if job_id != self.job_id or filename not in self.images.values():
            return None
        return (self.root / filename).read_bytes()

    def close(self):
        self.directory.cleanup()
