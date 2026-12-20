"""How loud a song is (integrated loudness, EBU R128, in LUFS), so the app can play every song at
about the same level, as streaming apps do (Apple Music's Sound Check, YouTube's loudness
normalisation). Songs are mastered anywhere from about -21 to -5 LUFS; without this the loud ones
come out 5-10 dB louder than in other apps."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

_I = re.compile(r"I:\s+(-?[\d.]+) LUFS")


def measure(path: Path | str) -> float | None:
    """The file's integrated loudness in LUFS (a few seconds for a song), None if ffmpeg can't tell."""
    try:
        r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", str(path), "-vn",
                            "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired):
        return None
    found = _I.findall(r.stderr)
    if not found:
        return None
    value = float(found[-1])
    return value if -70 < value < 0 else None
