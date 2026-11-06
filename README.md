
# GarD - Telegram Force Subscribe Bot

GarD is a Telegram bot built with Python, aiogram 3 and Supabase PostgreSQL.

## Features

- Owner-only control panel
- Configure up to 4 Force Subscribe channels
- Join request verification
- Single-message user progress updates
- Main channel join button
- Editable user instructions
- Text and photo broadcast
- Broadcast URL buttons
- User statistics
- PostgreSQL persistent storage
- Public and private channel invite-link rotation every 5 minutes
- Multiple Link Rotate channels and independently managed posts
- Automatic inline invite-button updates after each rotation
- HTTP health endpoint for Render

## Requirements

- Python 3.10+
- Telegram Bot Token
- Telegram Owner ID
- Supabase PostgreSQL connection URI

## Environment Variables

Configure these variables in Render:

- BOT_TOKEN
- OWNER_ID
- DATABASE_URL

Never upload real credentials to GitHub.

## Deploy on Render

1. Connect this GitHub repository to Render.
2. Select the `main` branch.
3. Use the `render.yaml` configuration.
4. Add the required environment variables.
5. Deploy the service.

## Telegram Setup

1. Add the bot as administrator to every Force Subscribe channel.
2. Enable Invite Users permission.
3. Configure private Join Request invite links in the Owner Panel.
4. Configure the main channel invite link.
5. Start the bot using `/start`.

## Database

GarD uses Supabase PostgreSQL through asyncpg.

Database tables are created automatically when the bot starts.

## Security

- Never share BOT_TOKEN.
- Never commit database passwords.
- Keep the GitHub repository private.

