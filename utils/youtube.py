"""YouTube link detection."""
from __future__ import annotations

import re

YOUTUBE_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?"
    r"(?:youtube\.com/(?:watch\?[^\s]*v=|shorts/|live/|embed/|v/)"
    r"|youtu\.be/)"
    r"([A-Za-z0-9_-]{6,})",
    re.IGNORECASE,
)


def find_youtube_url(text: str | None) -> str | None:
    if not text:
        return None
    match = YOUTUBE_RE.search(text)
    if not match:
        return None
    # Reconstruct a canonical URL we hand to yt-dlp.
    raw = match.group(0)
    if not raw.lower().startswith("http"):
        raw = "https://" + raw
    return raw
