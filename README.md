# GarD — Telegram Force Subscribe Bot

GarD is a single Telegram bot built with Python, aiogram 3 and PostgreSQL.

## Features

- Main Owner control panel
- Four owner workspaces features: Strict Entry, Link Rotate, Hourly Post and Request Approval
- Main Owner-only Broadcast to all active workspace audiences and Statistics
- Main Owner can add or revoke New User access using Telegram User IDs
- Each New User receives a unique audience deep link
- Separate PostgreSQL schema for Main Owner and every authorized New User
- Separate channels, instructions, requests, audience, message state, Link Rotate and Hourly Post data
- All Users statistics grouped by workspace for the Main Owner
- Automatic invite-link routing for join requests and membership updates
- HTTP health endpoint for Render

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

## How New User access works

1. The Main Owner opens New User and enters a numeric Telegram User ID.
2. GarD creates or reuses that user's isolated workspace and grants access.
3. GarD generates a unique audience link for that user.
4. The New User shares only their own link with their audience.
5. Audience members are routed to that workspace when they open the link.

New Users can use the four feature workflows but cannot access Broadcast, Statistics or New User management. The Main Owner's workspace remains separate. The Main Owner can inspect the combined All Users audience list from Statistics.

A Telegram channel can be assigned to only one GarD workspace at a time. This is necessary because Telegram membership updates identify the channel, not the workspace; rejecting duplicate assignments prevents ambiguous routing and cross-workspace data leakage.

## Deploy on Render

1. Connect this GitHub repository to Render.
2. Select the `main` branch.
3. Use the `render.yaml` configuration.
4. Set `BOT_TOKEN`, `OWNER_ID` and `DATABASE_URL` in Render.
5. Deploy.

## Telegram setup

1. Add GarD as an administrator to each channel managed by a workspace.
2. Grant only the permissions required by the selected feature.
3. Configure Backup Channels and the Target Channel under Strict Entry.
4. Configure Request Approval channels separately if you want their join requests auto-approved.
5. Configure Link Rotate and Hourly Post independently in each workspace.
6. The Main Owner uses Broadcast only for the Main Owner audience.

## Database and isolation

GarD uses PostgreSQL through asyncpg. Tables are initialized automatically. Each authorized New User has a separate schema; the Main Owner's existing public schema remains the Main Owner workspace. Shared routing tables store only the owner mapping needed to direct audience links, channel events and old verification-message callbacks.

The startup migration backfills channel and invite routing from existing settings. If the same Telegram channel or invite link is configured by different owners, startup stops rather than guessing which workspace owns the event. Existing workspace records are not cleared.

## Security

- Never share `BOT_TOKEN`.
- Never commit database passwords.
- Keep the GitHub repository private.
