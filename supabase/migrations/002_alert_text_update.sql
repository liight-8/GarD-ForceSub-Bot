-- v2.2 follow-up: approved alert wording.  Only untouched defaults are
-- replaced; any owner-customised alert template is left exactly as-is.
UPDATE pv_texts
SET value = E'✦ New Post Alert 🔔\n◷ {time} · {channel}\n↗ Join Now - Stay Updated',
    updated_at = NOW()
WHERE key = 'alert_template'
  AND value IN (
      E'✦ NEW POST ALERT\n◷ {time} · {channel}\n↗ Join now, link badalti rehti hai',
      E'✦ New Post Alert 🔔\n◷ {time} · {channel}\n↗ Join now, link badalti rehti hai'
  );

INSERT INTO pv_schema_migrations(version) VALUES ('002_alert_text_update') ON CONFLICT DO NOTHING;
