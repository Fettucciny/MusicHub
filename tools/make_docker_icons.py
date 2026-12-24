"""Icons for MusicHub's containers in Unraid's Docker tab (server/icons/*.png).

An ink double note on the app's celadon, with a badge per helper: ncm (NetEase) = red record,
pot (YouTube token helper) = blue key. Public repo: the app icon's calligraphy is not used here.
Run: python tools/make_docker_icons.py (needs Pillow). server/deploy/deploy.sh installs them.
"""
from pathlib import Path

from PIL import Image, ImageDraw

S, OUT_SIZE = 1024, 256     # drawn large, then scaled down for smooth edges
OUT = Path(__file__).resolve().parent.parent / "server/icons"
TOP, BOTTOM = (0xD9, 0xE6, 0xEC), (0x93, 0xB1, 0xC0)
INK, WHITE = (0x17, 0x20, 0x24), (255, 255, 255)
RED, BLUE = (0xC6, 0x2F, 0x2B), (0x2B, 0x6C, 0xA8)
BX, BY, BR = 758, 758, 226  # badge centre and radius


def disc(d, x, y, r, fill):
    d.ellipse((x - r, y - r, x + r, y + r), fill=fill)


def record(d):
    disc(d, BX, BY, 150, WHITE)
    disc(d, BX, BY, 118, RED)
    disc(d, BX, BY, 86, WHITE)
    disc(d, BX, BY, 30, RED)


def key(d):
    disc(d, BX - 72, BY, 78, WHITE)
    disc(d, BX - 72, BY, 36, BLUE)
    d.rectangle((BX, BY - 20, BX + 156, BY + 20), fill=WHITE)
    d.rectangle((BX + 62, BY, BX + 94, BY + 70), fill=WHITE)
    d.rectangle((BX + 124, BY, BX + 156, BY + 84), fill=WHITE)


def icon(name, colour=None, badge=None):
    img = Image.new("RGB", (S, S))
    d = ImageDraw.Draw(img)
    for y in range(S):
        d.line((0, y, S, y), fill=tuple(round(a + (b - a) * y / S) for a, b in zip(TOP, BOTTOM)))
    # the note, moved up and left when a badge takes the corner
    o = -70 if badge else 0
    for x, y in ((372, 716), (672, 656)):
        d.ellipse((x - 112 + o, y - 84 + o, x + 112 + o, y + 84 + o), fill=INK)
    d.rectangle((436 + o, 300 + o, 484 + o, 716 + o), fill=INK)
    d.rectangle((736 + o, 240 + o, 784 + o, 656 + o), fill=INK)
    d.polygon([(436 + o, 300 + o), (784 + o, 232 + o), (784 + o, 352 + o), (436 + o, 420 + o)], fill=INK)
    if badge:
        disc(d, BX, BY, BR + 32, WHITE)
        disc(d, BX, BY, BR, colour)
        badge(d)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), 230, fill=255)
    img.putalpha(mask)
    img.resize((OUT_SIZE, OUT_SIZE), Image.LANCZOS).save(OUT / f"{name}.png", optimize=True)


OUT.mkdir(parents=True, exist_ok=True)
icon("musichub-server")
icon("musichub-ncm", RED, record)
icon("musichub-pot", BLUE, key)
print("docker icons written to", OUT)
