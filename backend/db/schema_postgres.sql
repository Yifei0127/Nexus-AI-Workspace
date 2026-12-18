-- Nexus — Version 10 schema (PostgreSQL / Supabase)
--
-- Seven tables. work_items is the centre: everything the user can act on,
-- whether synced from an external service or created in Nexus itself.
-- The rest support it — identity, credentials, caching, history, settings
-- and, from Version 10, the security audit trail.
--
-- Every table that holds user content carries a user_id and every query
-- filters on it. That is the isolation boundary: one tenant's rows are
-- unreachable from another tenant's request because the filter is in the
-- repository, not in the caller.

CREATE TABLE IF NOT EXISTS users (
    id           BIGSERIAL PRIMARY KEY,
    email        TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    -- The role this user's key carried when the row was created.
    -- Informational: authorisation is decided from the presented key on
    -- every request. Recorded so an access review can be answered from
    -- the database alone.
    role         TEXT NOT NULL DEFAULT 'member'
                 CHECK (role IN ('admin', 'member', 'viewer')),
    created_at   TEXT NOT NULL
);

-- Upgrade path for a database created by Version 4 to 9, which has no
-- role column. Harmless on a fresh database, where the column is already
-- present from the CREATE above.
ALTER TABLE users ADD COLUMN IF NOT EXISTS role TEXT NOT NULL DEFAULT 'member';

-- OAuth credentials, one row per user per service. Only the data access
-- tier reads these; no token is visible to the layers above.
--
-- From Version 10 access_token and refresh_token hold ciphertext, written
-- and read by data_access/crypto.py and marked with an 'enc:v1:' prefix.
-- expires_at and scopes stay in clear text: they are not secrets, and
-- leaving them readable lets a query find expiring tokens without
-- decrypting every row.
CREATE TABLE IF NOT EXISTS oauth_tokens (
    id            BIGSERIAL PRIMARY KEY,
    user_id       BIGINT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    service       TEXT NOT NULL,
    access_token  TEXT,
    refresh_token TEXT,
    expires_at    TEXT,
    scopes        TEXT,
    updated_at    TEXT NOT NULL,
    UNIQUE (user_id, service)
);

-- The core entity. An item either came from a connected service, where
-- source names the plugin and external_id is that service's own
-- identifier, or it was created in Nexus, where source is 'nexus' and
-- external_id is null.
--
-- The unique constraint on (user_id, source, external_id) is what makes a
-- re-sync an upsert rather than a duplicate: syncing twice updates the
-- existing rows instead of inserting a second copy.
CREATE TABLE IF NOT EXISTS work_items (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    source      TEXT NOT NULL,
    external_id TEXT,
    title       TEXT NOT NULL,
    notes       TEXT,
    due_at      TEXT,
    priority    TEXT NOT NULL DEFAULT 'medium'
                CHECK (priority IN ('high', 'medium', 'low')),
    status      TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'done', 'archived')),
    url         TEXT,
    extra       JSONB,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (user_id, source, external_id)
);

CREATE INDEX IF NOT EXISTS idx_items_due ON work_items (user_id, due_at);
CREATE INDEX IF NOT EXISTS idx_items_status ON work_items (user_id, status);
CREATE INDEX IF NOT EXISTS idx_items_source ON work_items (user_id, source);

-- Short-lived cache of what each service returned, keyed by service and
-- date window, so a repeated sync does not re-query the provider.
CREATE TABLE IF NOT EXISTS response_cache (
    cache_key  TEXT PRIMARY KEY,
    service    TEXT NOT NULL,
    payload    TEXT NOT NULL,
    stored_at  TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cache_expires ON response_cache (expires_at);

-- Every answered question, with which parser handled it and which
-- services contributed. Backs the agent trace view.
CREATE TABLE IF NOT EXISTS query_history (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT REFERENCES users (id) ON DELETE SET NULL,
    asked_at     TEXT NOT NULL,
    question     TEXT NOT NULL,
    intent       TEXT NOT NULL,
    parsed_by    TEXT NOT NULL,
    sources_used TEXT NOT NULL,
    cache_hits   INTEGER NOT NULL DEFAULT 0,
    item_count   INTEGER NOT NULL,
    duration_ms  INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_history_asked_at ON query_history (asked_at DESC);

CREATE TABLE IF NOT EXISTS preferences (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Version 10. Security-relevant events, separate from the application log
-- because they answer a different question and are kept for a different
-- reason. The application log is for diagnosing a fault and rotates away;
-- this is the record of who did what, which is what an access review or an
-- incident reconstruction reads.
--
-- Deliberately records the actor, not the payload: storing the body of a
-- request would put item titles, and anything a user typed, into a second
-- place that then also has to be protected.
CREATE TABLE IF NOT EXISTS audit_log (
    id          BIGSERIAL PRIMARY KEY,
    occurred_at TEXT NOT NULL,
    actor_email TEXT,
    actor_role  TEXT,
    action      TEXT NOT NULL,
    target      TEXT,
    outcome     TEXT NOT NULL CHECK (outcome IN ('allowed', 'denied')),
    detail      TEXT
);

CREATE INDEX IF NOT EXISTS idx_audit_occurred ON audit_log (occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_actor ON audit_log (actor_email);
