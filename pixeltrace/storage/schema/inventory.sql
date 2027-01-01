CREATE TABLE IF NOT EXISTS archive (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    media_root TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT,
    pixel_sha256 TEXT,
    status TEXT NOT NULL CHECK (status IN ('decoded', 'unsupported', 'error')),
    format TEXT,
    width INTEGER,
    height INTEGER,
    exif_json TEXT,
    captured_at TEXT,
    gps_latitude REAL,
    gps_longitude REAL,
    error TEXT,
    exif_error TEXT,
    wp_attachment_id INTEGER,
    wordpress_json TEXT,
    sources_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS latest_inventory (
    path TEXT PRIMARY KEY REFERENCES files (path)
);
CREATE TABLE IF NOT EXISTS stage_state (
    stage TEXT PRIMARY KEY,
    revision TEXT NOT NULL
);
