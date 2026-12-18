"""Settings from environment variables (MUSICHUB_*). Secrets never have defaults."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

SOURCES = ("netease", "ytmusic", "youtube")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(f"MUSICHUB_{name}", default).strip()


@dataclass
class Config:
    token: str                      # the app's bearer token (one user)
    data_dir: Path                  # database, phone copies, artwork, cookies
    music_dir: Path                 # the library on the array (lossless originals)
    netease_api: str                # a NeteaseCloudMusicApi-compatible server, "" = off
    netease_cookie_file: Path       # MUSIC_U cookie saved by the QR login
    youtube_cookies: Path           # Netscape cookies.txt from a Premium account, optional
    pot_provider: str               # bgutil-ytdlp-pot-provider base URL, "" = off
    source_order: list[str] = field(default_factory=lambda: list(SOURCES))
    netease_level: str = "lossless"  # standard, higher, exhigh, lossless, hires
    phone_bitrate: str = "256k"     # AAC copy sent to the phone when the original is lossless
    workers: int = 2
    version: str = "dev"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "musichub.db"

    @property
    def phone_dir(self) -> Path:
        return self.data_dir / "phone"

    @property
    def art_dir(self) -> Path:
        return self.data_dir / "artwork"


def load() -> Config:
    data = Path(_env("DATA_DIR", "./data"))
    order = [s for s in _env("SOURCE_ORDER", ",".join(SOURCES)).split(",") if s.strip() in SOURCES]
    return Config(
        token=_env("TOKEN"),
        data_dir=data,
        music_dir=Path(_env("MUSIC_DIR", "./music")),
        netease_api=_env("NETEASE_API").rstrip("/"),
        netease_cookie_file=Path(_env("NETEASE_COOKIE_FILE", str(data / "netease_cookie.txt"))),
        youtube_cookies=Path(_env("YOUTUBE_COOKIES", str(data / "youtube_cookies.txt"))),
        pot_provider=_env("POT_PROVIDER").rstrip("/"),
        source_order=[s.strip() for s in order] or list(SOURCES),
        netease_level=_env("NETEASE_LEVEL", "lossless"),
        phone_bitrate=_env("PHONE_BITRATE", "256k"),
        workers=int(_env("WORKERS", "2") or 2),
        version=_env("VERSION", "dev"),
    )
