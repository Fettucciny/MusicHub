"""Timing for lyrics that have none (plain text): the song is transcribed by Whisper (faster-whisper,
on the CPU; no speech detector, which takes singing over music for noise), with a time for every word, and the lyric lines are lined up with what was heard.

Sung words are often misheard, so the match is by characters, in order (difflib): a line counts as
heard when enough of its characters turn up in the transcript, and starts where its first heard
character does. Lines not heard (an instrumental, credits, a misheard verse) get times in between
the heard ones. Chinese is compared in simplified characters, so traditional lyrics match too.

The result is ordinary LRC, marked "[re:MusicHub aligned]" (players skip that tag); it is kept only
when enough of the lines were heard.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
from pathlib import Path

log = logging.getLogger("musichub")

MODEL = os.environ.get("MUSICHUB_ALIGN_MODEL", "small")
THREADS = int(os.environ.get("MUSICHUB_ALIGN_THREADS", "4"))
MARK = "[re:MusicHub aligned]"
MIN_HEARD = 0.4            # at least this share of the lines must be heard
LINE_HEARD = 0.3           # a line is heard when this share of its characters is
SECONDS_PER_CHAR = 0.22    # to step back from a line's first heard character to its start

_model = None
_model_lock = threading.Lock()
_t2s = None


def _whisper(models_dir: Path):
    global _model
    with _model_lock:
        if _model is None:
            from faster_whisper import WhisperModel
            _model = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=THREADS,
                                  download_root=str(models_dir))
        return _model


def _simplified(s: str) -> str:
    global _t2s
    if _t2s is None:
        try:
            from opencc import OpenCC
            _t2s = OpenCC("t2s").convert
        except Exception:  # noqa: BLE001 (without it, traditional lyrics just match less)
            _t2s = lambda x: x  # noqa: E731
    return _t2s(s)


def language(text: str) -> str | None:
    """Whisper's language for the lyrics, from their script (None: let it tell)."""
    kana = len(re.findall(r"[぀-ヿ]", text))
    hangul = len(re.findall(r"[가-힯]", text))
    han = len(re.findall(r"[一-鿿]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if kana > 10:
        return "ja"
    if hangul > 10:
        return "ko"
    if han > 10:
        return "zh"
    if latin > 20:
        return "en"
    return None


def chars(s: str) -> list[str]:
    """The characters compared: letters and digits, lower case, simplified Chinese."""
    return [c for c in _simplified(s.lower()) if c.isalnum()]


def plain_lines(text: str) -> list[str]:
    """The lines of plain lyrics, without tags ([ar:...]) and blank lines."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if line and not (line.startswith("[") and line.endswith("]")):
            out.append(line)
    return out


def _matches(a: list[str], b: list[str]) -> list[tuple[int, int]]:
    """The characters of `a` and `b` that line up, in order (longest common subsequence, over the
    whole song: a part sung twice goes with the lyrics' first copy, then the second; matching the
    longest run first, as difflib does, can pair the first copy with the second time it's sung)."""
    from array import array
    n, m = len(a), len(b)
    rows = [array("H", [0]) * (m + 1)]
    for i in range(1, n + 1):
        prev, row, ai = rows[-1], array("H", [0]) * (m + 1), a[i - 1]
        for j in range(1, m + 1):
            row[j] = prev[j - 1] + 1 if ai == b[j - 1] else (prev[j] if prev[j] >= row[j - 1] else row[j - 1])
        rows.append(row)
    out = []
    i, j = n, m
    while i and j:
        if a[i - 1] == b[j - 1] and rows[i][j] == rows[i - 1][j - 1] + 1:
            out.append((i - 1, j - 1)); i -= 1; j -= 1
        elif rows[i - 1][j] >= rows[i][j - 1]:
            i -= 1
        else:
            j -= 1
    return out[::-1]


def line_times(lines: list[str], heard: list[tuple[str, float]], duration: float) -> tuple[list[float], float]:
    """A start time for each line, from `heard` (each transcribed character and when), and the share
    of lines that were heard."""
    lyric: list[str] = []
    owner: list[int] = []                     # the line of each lyric character
    for i, line in enumerate(lines):
        cs = chars(line)
        lyric += cs
        owner += [i] * len(cs)
    first: dict[int, tuple[int, float]] = {}  # line -> (position of its first heard char, time)
    count = [0] * len(lines)
    for i, j in _matches(lyric, [c for c, _ in heard]):
        line = owner[i]
        count[line] += 1
        if line not in first:
            pos = i - owner.index(line)
            first[line] = (pos, heard[j][1])
    sizes = [max(1, len(chars(l))) for l in lines]
    anchors: dict[int, float] = {}
    last = -1.0
    for i in range(len(lines)):
        if i in first and count[i] >= max(1, LINE_HEARD * sizes[i]):
            pos, t = first[i]
            t = max(t - pos * SECONDS_PER_CHAR, last + 0.1, 0.0)
            if t < duration:
                anchors[i] = t
                last = t
    share = len(anchors) / max(1, len(lines))
    # lines between heard ones: spread by their length
    times: list[float | None] = [anchors.get(i) for i in range(len(lines))]
    known = sorted(anchors)
    for x, y in zip(known, known[1:]):
        gap = times[y] - times[x]
        total = sum(sizes[x:y])
        acc = 0
        for i in range(x + 1, y):
            acc += sizes[i - 1]
            times[i] = times[x] + gap * acc / total
    if known:
        for i in range(known[0] - 1, -1, -1):                       # before the first: 3 s apart
            times[i] = max(0.0, times[i + 1] - 3.0)
        for i in range(known[-1] + 1, len(lines)):                  # after the last
            times[i] = min(max(duration - 1, 0.0), times[i - 1] + 3.0)
    return [t or 0.0 for t in times], share


def _samples(audio: Path):
    """The song as Whisper hears it: 16 kHz mono floats (decoded by ffmpeg, which reads any file)."""
    import numpy as np
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(audio), "-vn", "-ac", "1", "-ar", "16000",
                        "-f", "f32le", "-"], capture_output=True, timeout=300)
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError("couldn't decode the song: " + r.stderr.decode(errors="replace")[-200:])
    return np.frombuffer(r.stdout, dtype=np.float32).copy()


def to_lrc(lines: list[str], times: list[float]) -> str:
    def stamp(t: float) -> str:
        m, s = divmod(max(0.0, t), 60)
        return f"[{int(m):02d}:{s:05.2f}]"
    return "\n".join([MARK] + [stamp(t) + line for t, line in zip(times, lines)]) + "\n"


def hear(audio: Path, language_of: str, models_dir: Path) -> tuple[list[tuple[str, float]], float]:
    """What's sung in `audio`: each transcribed character and when, and the audio's length."""
    model = _whisper(models_dir)
    segments, info = model.transcribe(_samples(audio), language=language(language_of), word_timestamps=True,
                                      vad_filter=False, condition_on_previous_text=False, beam_size=5)
    heard: list[tuple[str, float]] = []
    for seg in segments:
        for w in seg.words or []:
            cs = chars(w.word)
            step = (w.end - w.start) / max(1, len(cs))
            heard += [(c, w.start + i * step) for i, c in enumerate(cs)]
    return heard, info.duration


def align_best(audio: Path, texts: list[str], duration: float, models_dir: Path) -> tuple[str | None, float, int]:
    """(LRC, share of lines heard, which text) for the lyrics in `texts` that best fit the song in
    `audio` (heard once, then each text lined up with it): the lyrics found may be another song's
    with the same name. LRC is None when too little was heard of any of them to trust it."""
    texts = [t for t in texts if len(plain_lines(t)) >= 4]
    if not texts:
        return None, 0.0, -1
    heard, length = hear(audio, texts[0], models_dir)
    duration = duration or length
    best = (None, 0.0, -1)
    for i, text in enumerate(texts):
        lines = plain_lines(text)
        times, share = line_times(lines, heard, duration)
        log.info("aligned %s with lyrics %d: %d of %d lines heard (%d chars transcribed)", audio.name, i,
                 round(share * len(lines)), len(lines), len(heard))
        if share > best[1]:
            best = (to_lrc(lines, times), share, i)
    return (best[0] if best[1] >= MIN_HEARD else None), best[1], best[2]


def align(audio: Path, text: str, duration: float, models_dir: Path) -> tuple[str | None, float]:
    """(LRC, share of lines heard) for plain lyrics `text` of the song in `audio`; LRC is None
    when too little was heard to trust it."""
    lrc, share, _ = align_best(audio, [text], duration, models_dir)
    return lrc, share
