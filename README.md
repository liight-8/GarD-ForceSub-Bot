# GarD — Personal Telegram Force Subscribe Bot

GarD is a personal Telegram bot built with Python, aiogram 3 and PostgreSQL. Two configured Telegram IDs are **equal owners** of the same workspace: both can open the full management panel, use the same audience link and share all channels, settings and audience records.

## Features

- Strict Entry: Backup Channels, Target Channel, custom Intro/Outro and manual request decline
- Link Rotate: automatic invite-link rotation, post publishing and a Notify ON/OFF setting
- Hourly Post: interval publishing, one-time scheduling and a Notify ON/OFF setting
- Request Approval: automatic approval for requests received through configured invite links
- Broadcast: instant broadcast plus Scheduled Post, Post History and Broadcast Stats
- Audience list and profile details inside Statistics
- Confirmation before important actions such as channel removal, post publishing, scheduled post saving, broadcast sending and request decline
- English setup guides and audience instructions
- PostgreSQL storage and an HTTP health endpoint for Render

## Requirements

- Python 3.10+
- Telegram Bot Token
- Main Owner Telegram User ID (plus any additional equal owner IDs)
- PostgreSQL connection URI (Supabase is supported)

## Environment Variables

Configure these variables in Render:

- `BOT_TOKEN`
- `OWNER_ID`
- `OWNER_IDS` — optional comma-separated numeric IDs of additional equal owners. When omitted, the configured second personal owner ID is used.
- `DATABASE_URL`

Never upload real credentials or database passwords to GitHub.

## Owner and audience access

1. Both configured owner IDs open GarD and receive the identical owner control panel.
2. Both owners share the same personal audience link, shown with `/audience`.
3. Share that link with the intended audience.
4. Audience members who start GarD through that link are stored in the shared owner workspace.
5. No other Telegram user can open the owner panel.
6. Every owner has equal access to Strict Entry, Link Rotate, Hourly Post, Request Approval, Broadcast, Scheduled Post and Statistics.

Legacy New User access and share links are disabled at startup. Their old PostgreSQL schemas and records are retained as archived data; they are not included in the shared workspace's Statistics or Broadcast audience.

## Broadcast tools

The Broadcast panel provides four tools:

- **New Broadcast** — send a message now to every registered audience member, with optional URL buttons.
- **Scheduled Post** — save a post for a future delivery time in IST and cancel pending posts.
- **Post History** — inspect delivery reports for each broadcast.
- **Broadcast Stats** — total broadcasts, deliveries and failures.

Scheduled posts are delivered by the scheduled broadcast worker that starts with the bot. Only users who started the bot and are not blocked receive broadcasts.

## Notify controls

Notify appears only inside Hourly Post and Link Rotate.

- ON: Telegram sends a normal notification when the post is published.
- OFF: Telegram publishes silently without notifying subscribers.

The setting is saved in PostgreSQL and applies to future posts published by that feature.

## Deploy on Render

1. Connect this GitHub repository to Render.
2. Select the `main` branch.
3. Use the `render.yaml` configuration.
4. Set `BOT_TOKEN`, `OWNER_ID`, optional `OWNER_IDS` and `DATABASE_URL` in Render.
5. Deploy.

The keep-alive workflow pings `https://gard-forcesub-bot.onrender.com/health`, which matches the service name in `render.yaml`.

## Telegram setup

1. Add GarD as an administrator in every channel it manages.
2. Grant the permissions required by the feature:
   - Strict Entry and Request Approval: Invite Users.
   - Link Rotate: Invite Users and Post Messages.
   - Hourly Post: Post Messages.
3. Configure Backup Channels and the Target Channel under Strict Entry.
4. Configure Request Approval channels separately if you want their join requests approved automatically.
5. Add destinations and prepare posts in Link Rotate and Hourly Post.
6. Open Notify in either feature and choose ON or OFF.

## Database and safety

GarD uses PostgreSQL through asyncpg. Tables are initialized automatically. Both owner IDs route to the same public workspace. Legacy tenant schemas are not deleted; only their access tokens and routing indexes are disabled. Statistics and Broadcast query only the shared owner workspace's audience.
