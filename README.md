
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
- Separate Channel and Upload Post destination managers
- Upload Post preview and explicit Confirm Publish / Cancel step
- Multiple Link Rotate destinations and independently managed posts
- Automatic inline invite-button updates after each rotation
- Independent Interval and Schedule posting services with separate channel lists and ON/OFF controls
- Scheduled broadcasts with optional URL buttons, preview and confirmation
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
- CHILD_BOT_ENCRYPTION_KEY (Fernet key used to encrypt Child Bot tokens at rest)
- MASTER_BROADCAST_BATCH_SIZE (default 20 recipients per batch)
- MASTER_BROADCAST_BATCH_DELAY (default 2 seconds between batches)
- MASTER_BROADCAST_MESSAGE_DELAY (default 0.1 seconds between messages)

Never upload real credentials to GitHub. Generate a Fernet key for CHILD_BOT_ENCRYPTION_KEY and keep it only in Render environment variables or a local secret store. Do not rotate or delete this key after Child Bot tokens have been saved; without it, saved tokens cannot be decrypted.

## Deploy on Render

1. Connect this GitHub repository to Render.
2. Select the `main` branch.
3. Use the `render.yaml` configuration.
4. Add the required environment variables.
5. Deploy the service.

## Telegram Setup

1. Add the bot as administrator to each channel managed by GarD.
2. Grant only the permissions required by that feature (typically Post Messages and/or Invite Users).
3. Configure Backup Channels and the Target Channel under Strict Entry.
4. Configure Request Approval channels separately if you want their join requests auto-approved.
5. For Link Rotate, use Channel to manage rotation channels. Use Upload Post → Add Channel to maintain its separate publishing destinations.
6. Prepare an Upload Post, inspect the preview, and press Confirm Publish. Cancel leaves destination channels untouched.
7. For Hourly Post, configure Interval and Schedule independently. Each service has its own channels and posts; its ON/OFF switch pauses or resumes publishing without deleting saved posts.
8. Use Broadcast for immediate messages or Scheduled Post for a future IST delivery.
9. Start the bot using `/start`.

## Database

GarD uses Supabase PostgreSQL through asyncpg.

Database tables are created automatically when the bot starts.

## Security

- Never share BOT_TOKEN.
- Never commit database passwords.
- Keep the GitHub repository private.

