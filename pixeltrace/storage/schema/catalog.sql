CREATE TABLE IF NOT EXISTS photo_groups (
    id TEXT PRIMARY KEY,
    original_file TEXT NOT NULL REFERENCES files(path),
    signature TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    evidence_version TEXT
);
CREATE TABLE IF NOT EXISTS group_members (
    group_id TEXT NOT NULL REFERENCES photo_groups(id),
    path TEXT NOT NULL REFERENCES files(path),
    relation TEXT NOT NULL,
    match_method TEXT NOT NULL,
    match_score REAL NOT NULL,
    PRIMARY KEY (group_id, path)
);
CREATE TABLE IF NOT EXISTS grouping_rejections (
    path TEXT NOT NULL REFERENCES files(path),
    sha256 TEXT NOT NULL,
    main_path TEXT NOT NULL REFERENCES files(path),
    main_sha256 TEXT NOT NULL,
    PRIMARY KEY (path, sha256)
);
CREATE VIEW IF NOT EXISTS workflow_ready_groups AS
SELECT g.* FROM photo_groups g JOIN files main ON main.path=g.original_file
WHERE g.active AND NOT EXISTS (
    SELECT 1 FROM grouping_rejections r WHERE r.path=main.path AND r.sha256=main.sha256
) AND NOT EXISTS (
    -- Identical files and confirmed sizes of the main photo need no decision. A larger copy does,
    -- unless it is known to be generated from the main photo.
    SELECT 1 FROM group_members m JOIN files f USING(path)
    WHERE m.group_id=g.id AND m.path!=main.path AND (m.relation NOT IN ('exact','scaled')
        OR (f.width*f.height>main.width*main.height
            AND m.match_method NOT IN ('generated_size','wordpress_attachment_metadata'))) AND NOT EXISTS (
        SELECT 1 FROM grouping_rejections r WHERE r.path=f.path AND r.sha256=f.sha256
        AND r.main_path=main.path AND r.main_sha256=main.sha256
    )
);
CREATE TABLE IF NOT EXISTS photo_review_tags (
    path TEXT NOT NULL REFERENCES files(path),
    tag TEXT NOT NULL COLLATE NOCASE,
    PRIMARY KEY (path, tag)
);
CREATE TABLE IF NOT EXISTS unsure_matches (
    path TEXT NOT NULL REFERENCES files(path),
    candidate TEXT NOT NULL REFERENCES files(path),
    method TEXT NOT NULL,
    score REAL NOT NULL,
    PRIMARY KEY(path, candidate)
);
CREATE TABLE IF NOT EXISTS similar_photo_choices (
    first_path TEXT NOT NULL REFERENCES files(path),
    second_path TEXT NOT NULL REFERENCES files(path),
    first_sha256 TEXT NOT NULL,
    second_sha256 TEXT NOT NULL,
    selected_path TEXT REFERENCES files(path),
    PRIMARY KEY(first_path, second_path)
);
CREATE VIEW IF NOT EXISTS current_keep_both AS
SELECT r.* FROM similar_photo_choices r
JOIN files a ON a.path=r.first_path AND a.sha256=r.first_sha256
JOIN files b ON b.path=r.second_path AND b.sha256=r.second_sha256
WHERE r.selected_path IS NULL;

CREATE VIEW IF NOT EXISTS unresolved_similarity AS
SELECT u.* FROM unsure_matches u
WHERE NOT EXISTS (
    SELECT 1 FROM current_keep_both r
    WHERE r.first_path=min(u.path,u.candidate) AND r.second_path=max(u.path,u.candidate)
);
CREATE TABLE IF NOT EXISTS image_features (
    sha256 TEXT NOT NULL,
    version TEXT NOT NULL,
    dhash TEXT NOT NULL,
    points BLOB NOT NULL,
    descriptors BLOB NOT NULL,
    embedding BLOB,
    PRIMARY KEY(sha256, version)
);
CREATE TABLE IF NOT EXISTS grouping_comparisons (
    source_sha256 TEXT NOT NULL,
    target_sha256 TEXT NOT NULL,
    version TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY(source_sha256, target_sha256, version)
);
CREATE TABLE IF NOT EXISTS usages (
    id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL REFERENCES photo_groups(id),
    path TEXT NOT NULL REFERENCES files(path),
    page_url TEXT NOT NULL,
    alt_text TEXT,
    caption TEXT,
    title TEXT,
    context TEXT,
    image_url TEXT
);
CREATE TABLE IF NOT EXISTS places (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    parent_place TEXT REFERENCES places(id) DEFERRABLE INITIALLY DEFERRED,
    latitude REAL,
    longitude REAL,
    radius_m REAL,
    active INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS place_aliases (
    alias TEXT NOT NULL,
    place_id TEXT NOT NULL REFERENCES places(id),
    PRIMARY KEY(alias, place_id)
);
CREATE TABLE IF NOT EXISTS evidence (
    id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL REFERENCES photo_groups(id),
    version TEXT NOT NULL,
    path TEXT NOT NULL REFERENCES files(path),
    source TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    place_id TEXT REFERENCES places(id),
    strength INTEGER NOT NULL CHECK (strength BETWEEN 0 AND 3),
    origin_id TEXT NOT NULL,
    UNIQUE (group_id, id)
);
CREATE TABLE IF NOT EXISTS suggestions (
    id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL REFERENCES photo_groups(id),
    evidence_version TEXT NOT NULL,
    mode TEXT NOT NULL,
    trek TEXT REFERENCES places(id),
    camera_location TEXT REFERENCES places(id),
    subject TEXT REFERENCES places(id),
    primary_evidence_id TEXT,
    evidence_ids TEXT NOT NULL,
    confidence_level TEXT NOT NULL,
    reason TEXT NOT NULL,
    model_version TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    CHECK ((trek IS NULL AND camera_location IS NULL AND subject IS NULL)
           OR primary_evidence_id IS NOT NULL),
    FOREIGN KEY(group_id, primary_evidence_id) REFERENCES evidence(group_id, id)
);
CREATE TABLE IF NOT EXISTS current_suggestions (
    group_id TEXT PRIMARY KEY REFERENCES photo_groups(id),
    suggestion_id TEXT NOT NULL REFERENCES suggestions(id)
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY,
    group_id TEXT NOT NULL REFERENCES photo_groups(id),
    signature TEXT NOT NULL,
    suggestion_id TEXT REFERENCES suggestions(id),
    previous_id INTEGER REFERENCES decisions(id),
    restores_id INTEGER REFERENCES decisions(id),
    action TEXT NOT NULL CHECK(action IN ('approve','correct','reject','skip','undo')),
    actor TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    basis TEXT,
    trek TEXT REFERENCES places(id),
    camera_location TEXT REFERENCES places(id),
    subject TEXT REFERENCES places(id),
    rights TEXT NOT NULL CHECK(rights IN ('unknown','owned','licensed')),
    people TEXT NOT NULL CHECK(people IN ('unknown','none','consented','uncleared')),
    public_release INTEGER NOT NULL CHECK(public_release IN (0,1))
);
CREATE INDEX IF NOT EXISTS decisions_group ON decisions(group_id, signature, id);
CREATE TRIGGER IF NOT EXISTS decisions_no_update BEFORE UPDATE ON decisions
BEGIN SELECT RAISE(ABORT, 'decisions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS decisions_no_delete BEFORE DELETE ON decisions
BEGIN SELECT RAISE(ABORT, 'decisions are append-only'); END;
CREATE TABLE IF NOT EXISTS model_runs (
    id TEXT PRIMARY KEY,
    group_id TEXT REFERENCES photo_groups(id),
    model_version TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    trace_json TEXT NOT NULL,
    output_json TEXT NOT NULL,
    duration_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS eval_runs (
    id INTEGER PRIMARY KEY,
    suite TEXT NOT NULL,
    set_version TEXT,
    set_sha256 TEXT,
    created_at TEXT NOT NULL,
    report_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pipeline_runs (
    id INTEGER PRIMARY KEY,
    step TEXT NOT NULL,
    created_at TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    metrics_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_checks (
    check_id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL REFERENCES photo_groups(id),
    outcome TEXT NOT NULL,
    checked_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS evidence_lookup ON evidence(group_id, version);
CREATE INDEX IF NOT EXISTS members_path ON group_members(path);
CREATE INDEX IF NOT EXISTS usages_group ON usages(group_id);

CREATE TABLE IF NOT EXISTS group_overrides (
    path TEXT PRIMARY KEY REFERENCES files(path),
    sha256 TEXT NOT NULL,
    keeper TEXT NOT NULL REFERENCES files(path),
    keeper_sha256 TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('separate','keeper','member'))
);

CREATE TABLE IF NOT EXISTS photo_descriptions (
    sha256 TEXT PRIMARY KEY,
    revision TEXT NOT NULL,
    model TEXT NOT NULL,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photo_seo (
    path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    revision TEXT NOT NULL,
    description_revision TEXT NOT NULL,
    model TEXT NOT NULL,
    metadata_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photo_conditions (
    sha256 TEXT PRIMARY KEY,
    revision TEXT NOT NULL,
    estimates_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS group_approvals (
    signature TEXT PRIMARY KEY,
    approved_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS place_lookups (
    point TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    address_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photo_texts (
    sha256 TEXT NOT NULL,
    field TEXT NOT NULL CHECK(field IN ('title','alt_text','caption','description')),
    value TEXT NOT NULL,
    PRIMARY KEY(sha256, field)
);

CREATE TABLE IF NOT EXISTS photo_tags (
    sha256 TEXT PRIMARY KEY,
    tags TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photo_detail_edits (
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    revision TEXT NOT NULL,
    description TEXT,
    seo_json TEXT,
    PRIMARY KEY(path, sha256)
);
