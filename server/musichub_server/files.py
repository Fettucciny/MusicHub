"""Files on disk: where a song goes in the library, its tags, the AAC copy for the phone, artwork."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import subprocess
import threading
import unicodedata
from pathlib import Path

import httpx

from .sources import UA

_naming = threading.Lock()     # two songs filed at once must not pick the same free name
PHONE_READY = {"aac", "mp3", "alac"}    # codecs the iPhone plays that aren't worth re-encoding


# blank-looking characters some uploaders fill titles with (Hangul fillers, zero-width marks)
_INVISIBLE = re.compile("[\u115f\u1160\u3164\uffa0\u200b-\u200f\u2060\ufeff]")
MAX_NAME_BYTES = 150    # file systems allow 255 bytes a name; leaves room for "01 ", " (2)" and ".flac"


def safe(name: str, fallback: str) -> str:
    """A file or folder name: no path characters, no invisible filler, at most MAX_NAME_BYTES."""
    name = unicodedata.normalize("NFC", name or "")
    name = _INVISIBLE.sub("", name).strip()
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    raw = name.encode("utf-8")
    if len(raw) > MAX_NAME_BYTES:
        name = raw[:MAX_NAME_BYTES].decode("utf-8", "ignore").rstrip(" .")
    return name or fallback


def library_path(music_dir: Path, meta: dict, ext: str, old: Path | None = None) -> Path:
    """A free name for the song; `old`, the file it replaces, counts as free."""
    artist = safe(meta.get("album_artist") or (meta.get("artist") or "").split(" / ")[0], "Unknown Artist")
    album = safe(meta.get("album") or "", "Singles")
    title = safe(meta.get("title") or "", "Untitled")
    no = f"{int(meta['track_no']):02d} " if meta.get("track_no") else ""
    path = music_dir / artist / album / f"{no}{title}.{ext}"
    n = 2
    while path.exists() and path != old:
        path = music_dir / artist / album / f"{no}{title} ({n}).{ext}"
        n += 1
    return path


def probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                          "stream=codec_name,bit_rate,sample_rate:format=duration,bit_rate", "-of", "json", str(path)],
                         capture_output=True, text=True, timeout=60)
    data = json.loads(out.stdout or "{}")
    s = (data.get("streams") or [{}])[0]
    f = data.get("format") or {}
    bitrate = s.get("bit_rate") or f.get("bit_rate")
    return {"codec": s.get("codec_name"), "bitrate": int(bitrate) if str(bitrate).isdigit() else None,
            "sample_rate": int(s["sample_rate"]) if str(s.get("sample_rate", "")).isdigit() else None,
            "duration": float(f["duration"]) if f.get("duration") else None}


def fetch(url: str | None, timeout: int = 30) -> bytes | None:
    if not url:
        return None
    try:
        r = httpx.get(url, timeout=timeout, headers={"User-Agent": UA}, follow_redirects=True)
        r.raise_for_status()
        return r.content if len(r.content) > 1000 else None
    except httpx.HTTPError:
        return None


def save_artwork(art_dir: Path, data: bytes | None) -> str | None:
    if not data:
        return None
    art_dir.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha1(data).hexdigest()[:20] + (".png" if data[:4] == b"\x89PNG" else ".jpg")
    path = art_dir / name
    if not path.exists():
        path.write_bytes(data)
    return name


def tag(path: Path, meta: dict, cover: bytes | None, lyrics: str | None) -> None:
    """Writes title, artist, album, track, year, cover and lyrics in the file's own tag format."""
    import mutagen
    from mutagen.flac import FLAC, Picture
    from mutagen.id3 import APIC, ID3, TALB, TDRC, TIT2, TPE1, TPE2, TRCK, USLT
    from mutagen.mp4 import MP4, MP4Cover

    ext = path.suffix.lower()
    title, artist, album = meta.get("title") or "", meta.get("artist") or "", meta.get("album") or ""
    album_artist = meta.get("album_artist") or artist.split(" / ")[0]
    track, year = meta.get("track_no"), meta.get("year")
    mime = "image/png" if cover and cover[:4] == b"\x89PNG" else "image/jpeg"
    if ext == ".flac":
        f = FLAC(path)
        f["title"], f["artist"], f["album"], f["albumartist"] = title, artist, album, album_artist
        if track:
            f["tracknumber"] = str(track)
        if year:
            f["date"] = str(year)
        if lyrics:
            f["lyrics"] = lyrics
        if cover:
            f.clear_pictures()
            pic = Picture()
            pic.type, pic.mime, pic.data = 3, mime, cover
            f.add_picture(pic)
        f.save()
    elif ext in (".m4a", ".mp4", ".aac"):
        f = MP4(path)
        f["\xa9nam"], f["\xa9ART"], f["\xa9alb"], f["aART"] = title, artist, album, album_artist
        if track:
            f["trkn"] = [(int(track), 0)]
        if year:
            f["\xa9day"] = str(year)
        if lyrics:
            f["\xa9lyr"] = lyrics
        if cover:
            f["covr"] = [MP4Cover(cover, MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG)]
        f.save()
    elif ext == ".mp3":
        try:
            f = ID3(path)
        except mutagen.MutagenError:
            f = ID3()
        f.delall("APIC")
        f.add(TIT2(encoding=3, text=title)); f.add(TPE1(encoding=3, text=artist))
        f.add(TALB(encoding=3, text=album)); f.add(TPE2(encoding=3, text=album_artist))
        if track:
            f.add(TRCK(encoding=3, text=str(track)))
        if year:
            f.add(TDRC(encoding=3, text=str(year)))
        if lyrics:
            f.add(USLT(encoding=3, lang="und", desc="", text=lyrics))
        if cover:
            f.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=cover))
        f.save(path)
    elif ext in (".opus", ".ogg", ".webm"):
        f = mutagen.File(path)
        if f is None or f.tags is None:
            return      # webm has no tags mutagen can write; the database still has everything
        f["title"], f["artist"], f["album"], f["albumartist"] = title, artist, album, album_artist
        if cover:
            pic = Picture()
            pic.type, pic.mime, pic.data = 3, mime, cover
            f["metadata_block_picture"] = [base64.b64encode(pic.write()).decode()]
        f.save()


def phone_copy(original: Path, codec: str | None, phone_dir: Path, track_id: str, bitrate: str) -> tuple[Path, str]:
    """The file the iPhone downloads: the original when it's already AAC/MP3/ALAC, otherwise an
    AAC encode (lossless and Opus originals). No artwork inside: the app fetches that separately."""
    phone_dir.mkdir(parents=True, exist_ok=True)
    if codec in PHONE_READY:
        return original, codec
    out = phone_dir / f"{track_id}.m4a"
    tmp = out.with_suffix(".tmp.m4a")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(original), "-map", "0:a:0",
                    "-c:a", "aac", "-b:a", bitrate, "-movflags", "+faststart", str(tmp)],
                   check=True, timeout=600)
    tmp.replace(out)
    return out, "aac"


def move_into_library(tmp: Path, music_dir: Path, meta: dict, old: Path | None = None) -> Path:
    ext = tmp.suffix.lstrip(".") or "bin"
    folder = library_path(music_dir, meta, ext, old).parent
    folder.mkdir(parents=True, exist_ok=True)
    # the library is on another disk: copy first, then swap in, so a broken copy never replaces a good file
    part = folder / f".{tmp.name}.part"
    shutil.move(str(tmp), part)
    with _naming:
        dest = library_path(music_dir, meta, ext, old)
        part.replace(dest)
    return dest
