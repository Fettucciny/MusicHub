"""Music sources. Each one finds songs (search, details, playlists) and downloads them.

A candidate is a dict: source, source_id, title, artist, album, duration (s), track_no, year,
artwork_url, isrc (optional), extra (source-specific)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class Unavailable(Exception):
    """This source can't supply the song (not found, VIP only, preview only, region-locked...)."""


@dataclass
class Downloaded:
    path: Path
    ext: str


UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"
