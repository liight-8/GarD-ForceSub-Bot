-- Store Link Rotate schedules as seconds so one-minute rotation is supported.
-- Preserve all existing configured intervals by migrating hours to seconds.
ALTER TABLE pv_link_mappings
    ADD COLUMN IF NOT EXISTS interval_seconds INTEGER NOT NULL DEFAULT 43200;

UPDATE pv_link_mappings
SET interval_seconds = interval_hours * 3600
WHERE interval_seconds = 43200;

ALTER TABLE pv_link_mappings
    DROP CONSTRAINT IF EXISTS pv_link_mappings_interval_seconds_check;

ALTER TABLE pv_link_mappings
    ADD CONSTRAINT pv_link_mappings_interval_seconds_check
    CHECK (interval_seconds IN (60, 7200, 14400, 21600, 28800, 36000, 43200, 86400));

INSERT INTO pv_texts(key, value)
VALUES (
    'link_rotate_interval_seconds',
    COALESCE(
        (SELECT (value::integer * 3600)::text FROM pv_texts WHERE key = 'link_rotate_interval_hours'),
        '43200'
    )
)
ON CONFLICT (key) DO NOTHING;
