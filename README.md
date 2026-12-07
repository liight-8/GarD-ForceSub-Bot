# GarD — Personal Telegram Force Subscribe Bot

GarD is a single-owner Telegram bot built with Python, aiogram 3 and PostgreSQL. Only the configured Main Owner can access the management panel. Audience members use the owner's personal start link.

## Features

- Strict Entry: Backup Channels, Target Channel, custom Intro/Outro and manual request decline
- Link Rotate: automatic invite-link rotation, post publishing and a Notify ON/OFF setting
- Hourly Post: interval publishing, one-time scheduling and a Notify ON/OFF setting
- Request Approval: automatic approval for requests received through configured invite links
- Main Owner-only Broadcast and Statistics
- Audience list and profile details inside Statistics
- Confirmation before important actions such as channel removal, post publishing, scheduled post saving, broadcast sending and request decline
- English setup guides and audience instructions
- PostgreSQL storage and an HTTP health endpoint for Render

## Requirements

- Python 3.10+
- Telegram Bot Token
- Main Owner Telegram User ID
- PostgreSQL connection URI (Supabase is supported)

## Environment Variables

Configure these variables in Render:

- `BOT_TOKEN`
- `OWNER_ID`
- `DATABASE_URL`

Never upload real credentials or database passwords to GitHub.

## Owner and audience access

1. The Main Owner opens GarD and receives the owner control panel.
2. The Main Owner's personal audience link is shown in the owner chat.
3. Share that link with the intended audience.
4. Audience members who start GarD through that link are stored in the Main Owner's audience records.
5. No other Telegram user can open the owner panel.

Legacy New User access and share links are disabled at startup. Their old PostgreSQL schemas and records are retained as archived data; they are not included in the Main Owner's Statistics or Broadcast audience.

## Notify controls

Notify appears only inside Hourly Post and Link Rotate.

- ON: Telegram sends a normal notification when the post is published.
- OFF: Telegram publishes silently without notifying subscribers.

The setting is saved in PostgreSQL and applies to future posts published by that feature.

## Deploy on Render

1. Connect this GitHub repository to Render.
2. Select the `main` branch.
3. Use the `render.yaml` configuration.
4. Set `BOT_TOKEN`, `OWNER_ID` and `DATABASE_URL` in Render.
5. Deploy.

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

GarD uses PostgreSQL through asyncpg. Tables are initialized automatically. The Main Owner's existing public schema remains the active workspace. Legacy tenant schemas are not deleted; only their access tokens and routing indexes are disabled. Statistics and Broadcast query only the Main Owner's audience.

