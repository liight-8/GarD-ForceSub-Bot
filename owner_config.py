"""Owner identity configuration for GarD.

Both configured Telegram IDs are equal owners of the same personal workspace.
When ``OWNER_IDS`` is not set, the second personal owner ID below is used so
existing deployments keep equal access without any config change.
"""


SECOND_PERSONAL_OWNER_ID = 1705252001


def parse_owner_ids(primary_id, raw=None, fallback=()):
    """Return the full set of equal owner IDs.

    Args:
        primary_id: The numeric ID from ``OWNER_ID``.
        raw: Optional comma/space separated numeric IDs from ``OWNER_IDS``.
        fallback: IDs used only when ``raw`` is empty.

    A malformed value raises ``ValueError`` so a bad config never silently
    removes owner access from one of the configured accounts.
    """
    ids = {int(primary_id)}
    raw = (raw or "").strip()
    if raw:
        for value in raw.replace(",", " ").split():
            if not value.isdigit():
                raise ValueError(f"Invalid owner ID in OWNER_IDS: {value}")
            ids.add(int(value))
    else:
        ids.update(int(value) for value in fallback)
    return ids
