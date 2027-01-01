"""A table to fill in, for people whose website has no connector yet."""

from ..connectors.table import COLUMNS
from ..reporting.exporting import write_csv


def template(db):
    """One line for every main photo, so that only the details are left to write."""
    rows = db.execute("SELECT original_file FROM photo_groups WHERE active ORDER BY original_file")
    return write_csv(COLUMNS, ({"file": row["original_file"]} for row in rows))
