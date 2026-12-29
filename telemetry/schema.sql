CREATE TABLE IF NOT EXISTS weekly_totals (
    week TEXT PRIMARY KEY,
    active INTEGER NOT NULL CHECK (active >= 0),
    returning_count INTEGER NOT NULL CHECK (returning_count BETWEEN 0 AND active)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS weekly_tokens (
    week TEXT NOT NULL,
    digest BLOB NOT NULL CHECK (length(digest) = 32),
    PRIMARY KEY (week, digest)
) WITHOUT ROWID;
