-- Private - Vault v2.2 initial schema (Supabase PostgreSQL / Render).
-- Idempotent so the same file is safe for first deploy and re-runs.
-- Timestamps are stored in UTC;IST is only used for display.

CREATE TABLE IF NOT EXISTS pv_schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pv_channels (
    chat_id BIGINT PRIMARY KEY,
    title TEXT NOT NULL,
    username TEXT,
    public_link TEXT,
    chat_type TEXT NOT NULL DEFAULT 'channel',
    is_admin BOOLEAN NOT NULL DEFAULT FALSE,
    rights JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pv_feature_channels (
    feature TEXT NOT NULL,
    channel_id BIGINT NOT NULL REFERENCES pv_channels(chat_id) ON DELETE CASCADE,
    section TEXT NOT NULL DEFAULT 'default',
    settings JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (feature, channel_id, section)
);
CREATE INDEX IF NOT EXISTS pv_feature_channels_feature_idx ON pv_feature_channels(feature, section);

CREATE TABLE IF NOT EXISTS pv_texts (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pv_link_mappings (
    id BIGSERIAL PRIMARY KEY,
    source_chat_id BIGINT NOT NULL REFERENCES pv_channels(chat_id) ON DELETE CASCADE,
    destination_chat_id BIGINT NOT NULL REFERENCES pv_channels(chat_id) ON DELETE CASCADE,
    interval_hours INTEGER NOT NULL DEFAULT 12 CHECK (interval_hours IN (4, 6, 8, 10, 12, 24)),
    paused BOOLEAN NOT NULL DEFAULT FALSE,
    current_active_invite_link TEXT,
    invite_link_version INTEGER NOT NULL DEFAULT 0,
    -- A not-yet-committed new link is kept only while the staged rotation runs.
    pending_new_link TEXT,
    rotation_status TEXT NOT NULL DEFAULT 'idle'
        CHECK (rotation_status IN ('idle', 'pending', 'running')),
    next_run_at TIMESTAMPTZ,
    version INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (source_chat_id, destination_chat_id)
);
CREATE INDEX IF NOT EXISTS pv_link_mappings_due_idx
    ON pv_link_mappings(next_run_at) WHERE paused = FALSE;

CREATE TABLE IF NOT EXISTS pv_link_posts (
    id BIGSERIAL PRIMARY KEY,
    mapping_id BIGINT NOT NULL REFERENCES pv_link_mappings(id) ON DELETE CASCADE,
    destination_chat_id BIGINT NOT NULL,
    active_message_id BIGINT NOT NULL,
    content JSONB NOT NULL DEFAULT '{}'::jsonb,
    media_type TEXT NOT NULL DEFAULT 'text',
    owner_caption TEXT NOT NULL DEFAULT '',
    entities JSONB NOT NULL DEFAULT '[]'::jsonb,
    alert_block TEXT,
    alert_uploaded_at TIMESTAMPTZ,
    published_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    next_refresh_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'legacy', 'stale', 'retired')),
    version INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS pv_link_posts_mapping_idx ON pv_link_posts(mapping_id, status);
CREATE INDEX IF NOT EXISTS pv_link_posts_refresh_idx
    ON pv_link_posts(next_refresh_at) WHERE status IN ('active', 'legacy');
CREATE INDEX IF NOT EXISTS pv_link_posts_destination_idx
    ON pv_link_posts(destination_chat_id, status);

CREATE TABLE IF NOT EXISTS pv_alert_jobs (
    id BIGSERIAL PRIMARY KEY,
    mapping_id BIGINT NOT NULL REFERENCES pv_link_mappings(id) ON DELETE CASCADE,
    first_event_at TIMESTAMPTZ NOT NULL,
    latest_event_at TIMESTAMPTZ NOT NULL,
    due_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'done', 'superseded', 'cancelled')),
    version INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS pv_alert_jobs_one_active
    ON pv_alert_jobs(mapping_id) WHERE status IN ('pending', 'running');
CREATE INDEX IF NOT EXISTS pv_alert_jobs_due_idx ON pv_alert_jobs(due_at) WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS pv_replacement_operations (
    operation_id TEXT PRIMARY KEY,
    post_id BIGINT NOT NULL REFERENCES pv_link_posts(id) ON DELETE CASCADE,
    mapping_id BIGINT NOT NULL REFERENCES pv_link_mappings(id) ON DELETE CASCADE,
    operation_type TEXT NOT NULL CHECK (operation_type IN ('ALERT_REPOST', 'SAFETY_REFRESH')),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'sent', 'committed', 'done', 'superseded', 'failed')),
    old_message_id BIGINT NOT NULL,
    new_message_id BIGINT,
    expected_post_version INTEGER NOT NULL,
    invite_link_version INTEGER NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ,
    sent_at TIMESTAMPTZ,
    committed_at TIMESTAMPTZ,
    retry_count INTEGER NOT NULL DEFAULT 0,
    last_error_code TEXT,
    lease_until TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS pv_replacement_ops_post_idx
    ON pv_replacement_operations(post_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS pv_users (
    user_id BIGINT PRIMARY KEY,
    first_name TEXT NOT NULL DEFAULT '',
    username TEXT,
    join_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    blocked BOOLEAN NOT NULL DEFAULT FALSE,
    last_activity_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started BOOLEAN NOT NULL DEFAULT TRUE,
    welcome_sent BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS pv_users_activity_idx ON pv_users(last_activity_at);
CREATE INDEX IF NOT EXISTS pv_users_blocked_idx ON pv_users(blocked);

CREATE TABLE IF NOT EXISTS pv_pending_join_requests (
    user_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'declined', 'expired', 'failed')),
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, channel_id)
);

CREATE TABLE IF NOT EXISTS pv_user_invites (
    user_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    invite_link TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'used', 'expired', 'revoked', 'failed')),
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, channel_id)
);

CREATE TABLE IF NOT EXISTS pv_user_screens (
    user_id BIGINT PRIMARY KEY,
    chat_id BIGINT NOT NULL,
    message_id BIGINT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'strict_entry',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS pv_owner_screens (
    owner_id BIGINT PRIMARY KEY,
    chat_id BIGINT NOT NULL,
    message_id BIGINT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pv_approval_requests (
    channel_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'failed', 'duplicate')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_error_code TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (channel_id, user_id)
);
CREATE INDEX IF NOT EXISTS pv_approval_requests_due_idx
    ON pv_approval_requests(next_attempt_at) WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS pv_broadcasts (
    operation_id TEXT PRIMARY KEY,
    content JSONB NOT NULL,
    buttons JSONB NOT NULL DEFAULT '[]'::jsonb,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'sending', 'cancelled', 'done')),
    total INTEGER NOT NULL DEFAULT 0,
    sent INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    blocked INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS pv_broadcast_recipients (
    operation_id TEXT NOT NULL REFERENCES pv_broadcasts(operation_id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'sent', 'failed', 'blocked')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error_code TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (operation_id, user_id)
);
CREATE INDEX IF NOT EXISTS pv_broadcast_recipients_due_idx
    ON pv_broadcast_recipients(operation_id, status);

CREATE TABLE IF NOT EXISTS pv_locks (
    lock_key TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pv_error_dedup (
    fingerprint TEXT PRIMARY KEY,
    last_notified_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    count INTEGER NOT NULL DEFAULT 1
);

INSERT INTO pv_schema_migrations(version) VALUES ('001_initial') ON CONFLICT DO NOTHING;
