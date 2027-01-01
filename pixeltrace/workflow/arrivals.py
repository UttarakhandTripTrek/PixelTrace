from pathlib import Path

from watchfiles import DefaultFilter, watch

from ..agents.inventory.worker import discover
from ..configuration.settings import INPUT_PATHS
from ..intake.provenance import SOURCE_MANIFEST


def file_stamp(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


class Arrivals:
    def __init__(self, settings):
        self.media = settings.media
        self.force_polling = settings.force_polling
        self.filter = DefaultFilter()
        self.linked = frozenset()
        self.configure(settings)

    def configure(self, settings):
        self.inputs = {name: path for name in INPUT_PATHS
                       if (path := getattr(settings, name)) is not None}
        self.excluded = set(self.inputs.values()) | {self.media / "sources.csv"}

    def snapshot(self):
        errors = []
        photos = {}
        parents = set()
        folders = []
        for path in discover(self.media, self.excluded, errors, folders):
            if (stamp := file_stamp(path)) is not None:
                photos[path.relative_to(self.media).as_posix()] = stamp
                parents.add(path.parent)
        if errors:
            raise OSError(errors[0]["error"])
        self.linked = self.linked_folders(folders)
        inputs = {name: file_stamp(path) for name, path in self.inputs.items()}
        manifests = {str(parent.relative_to(self.media)): stamp for parent in parents
                     if (stamp := file_stamp(parent / SOURCE_MANIFEST)) is not None}
        if manifests:
            inputs["import_sources"] = manifests
        if reference_media := self.inputs.get("reference_media"):
            inputs["reference_files"] = sorted(
                (path.relative_to(reference_media).as_posix(), file_stamp(path))
                for path in discover(reference_media, self.excluded, errors)
            )
            if errors:
                raise OSError(errors[0]["error"])
        return photos, inputs

    def linked_folders(self, folders):
        """Real locations of folders linked into the archive, without nested repeats."""
        linked = []
        for folder in sorted({folder.resolve() for folder in folders}):
            if not folder.is_relative_to(self.media) and not any(folder.is_relative_to(root) for root in linked):
                linked.append(folder)
        return frozenset(linked)

    def notify(self, stopped, enqueue):
        fixed = {self.media, *(path.parent for path in self.inputs.values())}
        if (reference_media := self.inputs.get("reference_media")) and reference_media.is_dir():
            fixed.add(reference_media)
        while not stopped.is_set():
            linked = self.linked
            watched = fixed | {folder for folder in linked if folder.is_dir()}
            first = True
            for changes in watch(*sorted(watched), stop_event=stopped, watch_filter=self.relevant,
                                 force_polling=self.force_polling,
                                 debounce=400, step=100, yield_on_timeout=True, rust_timeout=500):
                # The first yield also closes the race between service startup and watcher registration.
                if first or changes:
                    enqueue()
                    first = False
                if self.linked != linked:
                    break

    def relevant(self, change, filename):
        path = Path(filename).resolve()
        if Path(filename).is_symlink():
            # The link itself sits in the archive while its target does not.
            return Path(filename).parent.resolve().is_relative_to(self.media) and self.filter(change, filename)
        if path in self.inputs.values():
            return True
        if path.name == SOURCE_MANIFEST and path.is_relative_to(self.media):
            return True
        return (path not in self.excluded
                and any(path.is_relative_to(root) for root in
                        (self.media, self.inputs.get("reference_media", self.media), *self.linked))
                and self.filter(change, filename))
