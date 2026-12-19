"""How well a search result fits the song that was shared: title, artists and length, 0..1."""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

AUTO_ACCEPT = 0.78      # at or above: downloaded without asking
REVIEW = 0.6            # between: downloaded, marked "check this match" in the app

VERSION_WORDS = ("live", "remix", "cover", "instrumental", "karaoke", "acoustic", "sped up", "slowed",
                 "nightcore", "8d", "伴奏", "现场", "翻唱", "纯音乐", "ライブ", "カバー", "inst.")
NOISE = re.compile(r"[\(\[【（「『]\s*(official|offical|mv|m/v|music video|lyric|lyrics|audio|visualizer|hd|hq|4k|"
                   r"官方|完整版|高音质|歌词|動態歌詞|动态歌词|中字|pv|full ver)[^\)\]】）」』]*[\)\]】）」』]", re.I)
FEAT = re.compile(r"\s*[\(\[（]?\s*(feat\.?|ft\.?|featuring|with)\s+[^\)\]）]*[\)\]）]?", re.I)
SPLIT_ARTISTS = re.compile(r"\s*(?:,|&|/|、|;|\bx\b|×|\bfeat\.?|\bft\.?|\band\b|和|与)\s*", re.I)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = NOISE.sub(" ", s)
    s = FEAT.sub(" ", s)
    s = re.sub(r"[\"'`“”‘’《》〈〉<>«»!?！？.,，。:：·・~～\-_/\\|]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def artists(s: str) -> list[str]:
    return [norm(a) for a in SPLIT_ARTISTS.split(s or "") if norm(a)]


def sim(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:   # "晴天" vs "晴天 (jay chou)"
        return 0.9 * min(len(a), len(b)) / max(len(a), len(b)) + 0.1
    return SequenceMatcher(None, a, b).ratio()


def artist_sim(want: str, got: str) -> float:
    wa, ga = artists(want), artists(got)
    if not wa:
        return 0.7      # unknown: neither helps nor hurts much
    if not ga:
        return 0.3
    return max(sim(w, g) for w in wa for g in ga)


def duration_sim(want: float | None, got: float | None) -> float:
    if not want or not got:
        return 0.8
    diff = abs(want - got)
    if diff <= 3:
        return 1.0
    return max(0.0, 1 - (diff - 3) / 25)


def version_penalty(want_title: str, got_title: str) -> float:
    w, g = (want_title or "").lower(), (got_title or "").lower()
    return 0.25 if any(v in g and v not in w for v in VERSION_WORDS) else 0.0


def score(want: dict, got: dict) -> float:
    if want.get("query"):       # free text such as "晴天 周杰伦": compare with title + artist both ways
        q, gt, ga = want["query"], got.get("title", ""), got.get("artist", "")
        t = max(sim(q, f"{gt} {ga}"), sim(q, f"{ga} {gt}"), sim(q, gt))
        return round(max(0.0, min(1.0, 0.85 * t + 0.15 - version_penalty(q, gt))), 3)
    t = sim(want.get("title", ""), got.get("title", ""))
    a = artist_sim(want.get("artist", ""), got.get("artist", ""))
    d = duration_sim(want.get("duration"), got.get("duration"))
    s = 0.5 * t + 0.3 * a + 0.2 * d - version_penalty(want.get("title", ""), got.get("title", ""))
    return round(max(0.0, min(1.0, s)), 3)


def same_length(want: dict, got: dict, slack: float = 4.0) -> bool:
    """False when both lengths are known from a catalog and differ by more than `slack` seconds:
    then it's most likely another version (radio edit, remix, live, extended). A YouTube video's
    length isn't a catalog length (intros, outros), so a want from YouTube is never judged by it."""
    a, b = want.get("duration"), got.get("duration")
    if not a or not b or want.get("source") in ("youtube", None) or want.get("query"):
        return True
    return abs(float(a) - float(b)) <= slack


def best(want: dict, candidates: list[dict]) -> tuple[dict | None, float]:
    scored = sorted(((score(want, c), i, c) for i, c in enumerate(candidates)), key=lambda x: (-x[0], x[1]))
    return (scored[0][2], scored[0][0]) if scored else (None, 0.0)


def split_video_title(title: str, channel: str = "") -> tuple[str, str]:
    """'周杰伦 Jay Chou【晴天 Sunny Day】Official MV' or 'Queen - Bohemian Rhapsody (Official Video)'
    -> (title, artist). Falls back to the channel name as the artist."""
    t = NOISE.sub(" ", unicodedata.normalize("NFKC", title or ""))
    t = re.sub(r"\b(official|music|video|mv|audio|lyrics?)\b", " ", t, flags=re.I)
    m = re.search(r"[【「『《](.+?)[】」』》]", t)
    if m:
        artist = re.sub(r"\s+", " ", t[:m.start()]).strip(" -|") or channel
        return m.group(1).strip(), artist
    for sep in (" - ", " – ", " — ", " | ", "-"):
        if sep in t:
            left, right = t.split(sep, 1)
            return _trim(right), left.strip()
    artist = re.sub(r"\s*-\s*topic$", "", channel or "", flags=re.I).replace("VEVO", "").strip()
    return _trim(t), artist


def _trim(text: str) -> str:
    """Spaces and separators off the ends, and a bracket left on its own there ("(Live)" stays)."""
    t = re.sub(r"\s+", " ", text).strip(" -|")
    for o, c in ("()", "[]"):
        if t.startswith(o) and t.count(o) > t.count(c):
            t = t[1:]
        if t.endswith(c) and t.count(c) > t.count(o):
            t = t[:-1]
    return t.strip(" -|")
