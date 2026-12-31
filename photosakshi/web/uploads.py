"""Read a browser folder selection with Werkzeug's multipart parser."""

from contextlib import ExitStack

from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.formparser import parse_form_data

from ..intake.archive import add_uploaded_folder


def import_folder(stream, content_type, length, archive, max_bytes):
    if length <= 0:
        raise ValueError("Choose a folder to upload.")
    if length > max_bytes:
        raise RequestEntityTooLarge(description="The selected folder exceeds the configured upload limit.")
    environ = {
        "REQUEST_METHOD": "POST",
        "CONTENT_TYPE": content_type,
        "CONTENT_LENGTH": str(length),
        "wsgi.input": stream,
    }
    _, _, files = parse_form_data(environ, max_content_length=max_bytes,
                                  max_form_memory_size=500_000, max_form_parts=10_000, silent=False)
    with ExitStack() as cleanup:
        for _, uploaded in files.items(multi=True):
            cleanup.callback(uploaded.close)
        return add_uploaded_folder(
            ((uploaded.filename, uploaded.stream) for uploaded in files.getlist("photos")), archive,
        )
