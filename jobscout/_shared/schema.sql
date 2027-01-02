CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    dedup_key TEXT UNIQUE,
    source TEXT,
    collector TEXT,
    source_id TEXT,
    url TEXT,
    apply_url TEXT,
    title TEXT,
    company TEXT,
    location_text TEXT,
    state TEXT,
    city TEXT,
    remote_type TEXT,
    salary_min REAL,
    salary_max REAL,
    salary_interval TEXT,
    salary_source TEXT,
    description TEXT,
    posted_at TEXT,
    first_seen TEXT,
    status TEXT DEFAULT 'new',
    grp TEXT,
    score_json TEXT,
    decision_json TEXT,
    review_reason TEXT,
    llm_note TEXT,
    trace_json TEXT,
    verdict TEXT,
    verdict_reason TEXT,
    verdict_at TEXT,
    top_applicant INTEGER,
    last_seen TEXT,
    closed_at TEXT,
    closed_reason TEXT,
    checked_at TEXT,
    close_strikes INTEGER DEFAULT 0,
    keep_open INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT,
    finished_at TEXT,
    status TEXT,
    summary_json TEXT
);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS applied (
    url TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS tailorings (
    id INTEGER PRIMARY KEY,
    job_id INTEGER REFERENCES jobs(id),
    created_at TEXT,
    draft_json TEXT,
    diff_html TEXT,
    approved INTEGER DEFAULT 0,
    pdf_path TEXT
);
