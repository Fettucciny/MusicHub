"""Draws the app icon (1024 px, no transparency): a coral-to-violet gradient with a white
double note over a 'download' arc. Run: python tools/make_icon.py (needs Pillow)."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

S = 1024
OUT = Path(__file__).resolve().parent.parent / "MusicHub/Support/Assets.xcassets/AppIcon.appiconset/icon.png"

top, bottom = (249, 97, 97), (112, 64, 214)
img = Image.new("RGB", (S, S))
px = img.load()
for y in range(S):
    for x in range(S):
        t = (0.65 * y + 0.35 * x) / S
        px[x, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))

layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(layer)
white = (255, 255, 255, 255)
# two note heads
d.ellipse((250, 600, 450, 760), fill=white)
d.ellipse((590, 540, 790, 700), fill=white)
# stems
d.rectangle((410, 250, 450, 690), fill=white)
d.rectangle((750, 190, 790, 630), fill=white)
# beam
d.polygon([(410, 250), (790, 190), (790, 300), (410, 360)], fill=white)
# arc underneath: "comes to your phone"
d.arc((200, 300, 824, 924), start=30, end=150, fill=(255, 255, 255, 170), width=34)

shadow = layer.split()[3].filter(ImageFilter.GaussianBlur(18))
img.paste((60, 20, 90), (0, 18), Image.eval(shadow, lambda a: a // 4))
img.paste(layer, (0, 0), layer)
OUT.parent.mkdir(parents=True, exist_ok=True)
img.save(OUT)
print(OUT)
