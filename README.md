# Private - Vault v2.2

Owner-only Telegram control panel for rotating private-channel invite links inside public posts, Strict Entry, Request Approval, Statistics and Broadcast. Built with Python 3.11+, aiogram 3, Supabase PostgreSQL, APScheduler and a Render Free Web Service in webhook mode.

**Status:** complete implementation of `Private_Vault_Complete_Master_Specification_v2.2.pdf`. The former GarD implementation is preserved untouched under `legacy/` as a backup; it is not imported or started.

## Owner access

`OWNER_ID` is the primary owner. Both the primary ID and the equal owner IDs from `OWNER_IDS` (or the second personal ID configured in `config.py`) have **identical full access** to the shared workspace — approved owner decision, 2026-12-08. Everyone else is a normal user and never sees owner-only controls, IDs or technical errors.

Owner `/start` removes the previous menu message where possible and sends a fresh menu at the bottom:

```text
Hello Light
Nobody is coming to save your condition. ✦
```

Buttons: `Link Rotate | Strict Entry` / `Request Approval` / `Statistics` / `Broadcast`. All screens use the same HTML style (`<b>` titles, plain body). All times are stored in UTC and displayed in 12-hour IST.

## Features

### Link Rotate

- Private **source** channels map explicitly to public **destination** channels. Each mapping owns its invite link, interval, pause state, next run and tracked posts.
- Intervals are exactly six: 4 / 6 / 8 / 10 / 12 / 24 hours (3×2 grid). Changing one applies immediately (`next = now + interval`). Pause keeps the current link; Start restarts the full interval.
- New Post accepts exactly one text/photo/video/document item with optional caption. Albums are not supported in this publishing flow. Preview shows the final caption and JOIN CHANNEL button before confirmation. Captions are checked against 1024 (media) / 4096 (text) characters.
- Payloads (file ID or text, caption, entities, media type, mapping IDs) are saved in PostgreSQL; clearing the bot chat does not break operation.
- Staged rotation (database lease + version CAS): create new link → edit every active tracked button in rate-limited batches → revoke the previous link only after all required edits succeed. Revoked URLs are discarded immediately, never logged or stored in history. A confirmed deleted/inaccessible post is marked stale and the owner is notified; ambiguous failures are retried.
- Up to **20 tracked posts per public destination**. A 21st publication requires an explicit owner decision: cancel, or retire a selected old post after its removal is confirmed. A post is never silently untracked with a dead button.
- Rotate Now requires confirmation; Pause/Start and interval changes do not.

### New Post Alert and automatic refresh

- Only normal content (text/photo/video/document) in configured private sources triggers an alert; service messages and edits do not. Albums are explicitly ignored (one alert per item is never generated); this is documented here per §5.1.
- The owner caption stays on top. The default editable alert block below it is:

```text
✦ New Post Alert 🔔
◷ {time} · {channel}
↗ Join now, link badalti rehti hai
```

`{time}` is the upload time in IST (12-hour) and `{channel}` is the source title. Edit / Preview / Reset are available.

- One 10-minute timer per mapping/window: extra uploads only update the displayed time. Caption edits are silent (no notification, no move). At the end of the window one fresh copy is published at the bottom, then the old copy is deleted where Telegram allows.
- Every tracked post also refreshes at **47 hours** from its actual successful publication time — before Telegram's 48-hour delete limit. Scheduled refresh preserves the alert caption exactly and uses the current invite link.
- Alert repost, 47-hour refresh and link rotation share one durable replacement record and DB lease per post. Stale workers re-read state and mark obsolete jobs `SUPERSEDED`. A new copy is confirmed before the old one is deleted; if deletion fails, the old copy is kept as `legacy` with its button still updated and the owner is notified once.
- Rotation schedules are independent of alerts and refresh jobs.

### Strict Entry

- Backup and Target channel lists are separate and each channel is added by the Telegram channel picker with an explicit section choice and feature-specific permission check.
- `/start` saves the user and shows one message with context text, one button per Backup channel and CHECK. The previous message is removed where possible. Joins are detected via `chat_member` updates; CHECK performs a live `getChatMember` verification. A pending join request counts as Done only for join-request backups. Temporary API errors show a friendly retry line and never permanently block a user.
- After all Backups are Done, Target buttons appear. Public Targets use their public link. Private Targets get one per-user invite link with a **10-minute expiry** and `member_limit=1` (a simultaneous-member limit, not true single use); it is revoked after a confirmed join. Join-request links and `member_limit` are never combined.
- Context, welcome and no-channel texts are editable with Edit / Preview / Reset. No permanent join history is stored; only temporary pending-request state is kept and cleaned when resolved or expired.

### Request Approval

- Only channels explicitly added under Request Approval are handled. Requests are deduplicated, queued with a short 2–3 second delay and approved with bounded retry. The welcome DM template supports `{channel}` with Edit / Preview / Reset.
- If the DM fails because the user has not started the bot, the approval still stands; the owner is notified once and no retry or reversal is performed.
- Users who never pressed `/start` are never added to Statistics or Broadcast.

### Statistics

Counts only `/start` users and excludes all owner IDs: Total Users, Active Users (activity in last 30 days), Blocked Users (latest known delivery state, not instantaneous) and New Users Today (IST). User list is paginated 10 per page with name + ID buttons; profiles show ID, name, @username, join date, status and a `tg://user?id=` link. Search accepts name, @username or ID; CSV export contains `id, name, username, join date, status`.

### Broadcast

Compose one text/photo/video/sticker/document item (or a link), optional `Label | https://url` inline buttons, preview, confirm. No reply-keyboard buttons. Recipients are started, non-blocked users only. Delivery is throttled, honours Telegram `RetryAfter`, tracks blocked users and has a cancel action. Each broadcast has an operation ID and a per-recipient ledger (`pending / sent / failed / blocked`, unique per operation + user). After a restart only Pending recipients resume; Sent recipients are never intentionally resent. Retry attempts are bounded (5). A final report is sent to the owner and transient progress is cleaned up; terminal summaries are retained.

## Deployment

### 1. Supabase

1. Create a Supabase project.
2. Run [`supabase/migrations/001_initial.sql`](supabase/migrations/001_initial.sql) in the Supabase SQL editor. The file is idempotent and creates all tables, constraints and indexes.
3. Copy the connection string from Project Settings → Database (use the transaction pooler URL) into `DATABASE_URL` with `DATABASE_SSL=require`.

Backups: use Supabase's database backups or `pg_dump "$DATABASE_URL" > backup.sql`. Restore with `psql "$DATABASE_URL" < backup.sql`, then re-run the migration files. Migrations are applied automatically on every application start and recorded in `pv_schema_migrations`; adding a future `002_*.sql` file upgrades an existing database safely.

### 2. Render

1. Connect this repository to Render and select `main`; `render.yaml` is detected automatically.
2. Set every environment variable listed in [`.env.example`](.env.example). Generate `WEBHOOK_SECRET` with `openssl rand -hex 32`.
3. Set `WEBHOOK_BASE_URL` to the Render service URL (no trailing slash). The app registers `WEBHOOK_PATH` with the secret token on startup and validates the `X-Telegram-Bot-Api-Secret-Token` header on every update.
4. `GET /health` and `GET /` are liveness endpoints.
5. If `WEBHOOK_BASE_URL` is unset the app falls back to long polling for local development; `DATABASE_URL` is still required.

Render Free can sleep. APScheduler ticks every 30 seconds while the process is alive, and overdue jobs are recovered from PostgreSQL on startup and on relevant incoming updates. An optional GitHub Actions keep-alive ping can be enabled by setting the repository variable `KEEPALIVE_URL` to the `/health` URL; it is not a required dependency.

### 3. First run

1. Add the bot as administrator in every channel it manages, granting only the rights the feature needs (see below).
2. In Link Rotate, add a private Source and a public Destination with the channel picker. A mapping is created automatically; choose its interval.
3. In Strict Entry add Backup and/or Target channels with their section, and edit the texts if needed.
4. In Request Approval add channels that should be auto-approved.
5. Use New Post to publish and track a post. Verify JOIN CHANNEL, Rotate Now, alert and refresh.
6. `/start` as an owner opens the panel; `/start` as a normal user shows Strict Entry.

Feature-specific rights checked during setup: Link Rotate source = admin + invite rights and access to channel posts; public destination = post, edit and delete messages; Strict Entry Backup/Target = admin + invite-link rights; Request Approval = admin + invite/approve rights. Missing rights are reported to the owner individually; unrelated permissions are not demanded. When the bot is added, kicked or loses admin rights, the owner is notified with the channel name and a short-lived `createChatInviteLink` (never `exportChatInviteLink`), with an explicit Add to feature action. Complete removal cleans all feature references; feature-only permission loss disables only that feature's association.

## Storage, retention and assumptions

- Supabase PostgreSQL is the only source of truth for schedules, links, payloads, locks and ledgers. Notification delivery does not guarantee execution while the process is stopped; delayed jobs are recovered safely.
- Only the current active invite link is stored. Pending links exist only during a staged rotation. Revoked URLs are never kept in history, logs or errors. Active payloads and metadata needed for refresh/rotation are kept.
- Temporary data (pending join requests, completed alert jobs, pending broadcast recipients) is cleaned when no longer needed. Terminal replacement operations and broadcast summaries are retained for reconciliation and diagnosis, with invite URLs redacted.
- Bot tokens, database credentials and full invite URLs are never logged.
- `member_limit=1` is a simultaneous-member limit, not true one-time use; per-user links are revoked after confirmed joins.
- Telegram refuses to delete ordinary channel messages older than 48 hours. If a refresh cannot delete the previous copy, it is kept as `legacy` and still updated; the owner is notified.
- Telegram rate limits can delay batches. Progress is persisted and resumed, not skipped.
- Exactly-once delivery cannot be guaranteed across the crash window after Telegram accepts a send but before PostgreSQL records `sent`. Operation IDs, unique constraints, state reconciliation and careful retries minimise duplicates.
- The 47-hour refresh is a safety margin, not a guarantee during a long outage or Render sleep.
- Albums are ignored by New Post Alert (§5.1 allows this if documented).

## Tests

```bash
pip install -r requirements.txt pytest
pytest -q
python -m compileall -q .
```

`tests/test_domain.py` covers the critical pure rules (owner IDs, alert rendering, caption limits, 20-post cap, CAS/stale-worker guards, revocation safety, error classification, CSV, button validation). `tests/test_spec_contract.py` checks the v2.2 structural acceptance contract. GitHub Actions additionally applies the migration to PostgreSQL and imports every application module.

## Delivery note

This repository is the working source. The specification's "ZIP only, no GitHub changes" instruction was superseded by the owner's explicit request to implement directly in the GitHub repository; no commit or push is performed by the agent.
