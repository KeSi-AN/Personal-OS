"""Draws the Donna app icon: a white D with a gold sparkle on the dashboard's blue.

    uv run python mobile/tool/make_icon.py      (from the Personal-OS folder)

Writes the Android launcher icons: the adaptive icon (background colour, foreground and a
monochrome layer for Android 13 themed icons) and the legacy square ones, plus
mobile/assets/icon.png (1024 px) to look at.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "android" / "app" / "src" / "main" / "res"
TOP, BOTTOM = (0x45, 0x6B, 0xF0), (0x1D, 0x2E, 0x8F)  # the dashboard's blue, lighter to deeper
GOLD = (0xFF, 0xC8, 0x57)
FONT = Path("C:/Windows/Fonts/segoeuib.ttf")
M = 1024  # master size


def gradient(size: int) -> Image.Image:
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            t = (x * 0.35 + y * 0.65) / size  # light from the top left
            px[x, y] = tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM, strict=True))
    return img


def sparkle(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, fill: object) -> None:
    """A four-point star: long points up/down/left/right, pinched waist."""
    w = r * 0.28
    pts = [(cx, cy - r), (cx + w, cy - w), (cx + r, cy), (cx + w, cy + w),
           (cx, cy + r), (cx - w, cy + w), (cx - r, cy), (cx - w, cy - w)]  # fmt: skip
    draw.polygon(pts, fill=fill)


def glyph(
    size: int, scale: float, *, gold: object = GOLD, white: object = "white", shadow: bool = True
) -> Image.Image:
    """The D and its sparkle on transparent, `scale` of the canvas wide."""
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    font = ImageFont.truetype(str(FONT), round(size * 0.62 * scale))
    box = d.textbbox((0, 0), "D", font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    x = (size - w) / 2 - box[0] - size * 0.03 * scale
    y = (size - h) / 2 - box[1] + size * 0.02 * scale
    if shadow:
        soft = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        ImageDraw.Draw(soft).text((x, y + size * 0.012), "D", font=font, fill=(10, 20, 70, 90))
        layer.alpha_composite(soft.filter(ImageFilter.GaussianBlur(size * 0.012)))
    d.text((x, y), "D", font=font, fill=white)
    cx, cy = size / 2 + w * 0.48, size / 2 - h * 0.42
    sparkle(d, cx, cy, size * 0.115 * scale, gold)
    sparkle(d, cx + size * 0.105 * scale, cy + size * 0.12 * scale, size * 0.045 * scale, gold)
    return layer


def rounded(img: Image.Image, radius: float) -> Image.Image:
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *img.size), radius=radius, fill=255)
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.paste(img, mask=mask)
    return out


def main() -> None:
    # Legacy (pre-Android 8) and the preview: the whole icon in one square.
    full = gradient(M).convert("RGBA")
    full.alpha_composite(glyph(M, 1.0))
    preview = rounded(full, M * 0.22)
    (ROOT / "assets").mkdir(exist_ok=True)
    preview.save(ROOT / "assets" / "icon.png")
    # Adaptive: 108 dp layers, the glyph inside the 66 dp safe circle.
    fg = glyph(M, 0.62)
    bg = gradient(M)
    mono = glyph(M, 0.62, gold="white", white="white", shadow=False)  # Android tints it
    dens = {"mdpi": 1, "hdpi": 1.5, "xhdpi": 2, "xxhdpi": 3, "xxxhdpi": 4}
    for name, k in dens.items():
        d = RES / f"mipmap-{name}"
        d.mkdir(parents=True, exist_ok=True)
        legacy = round(48 * k)
        preview.resize((legacy, legacy), Image.LANCZOS).save(d / "ic_launcher.png")
        layer = round(108 * k)
        fg.resize((layer, layer), Image.LANCZOS).save(d / "ic_launcher_foreground.png")
        bg.resize((layer, layer), Image.LANCZOS).save(d / "ic_launcher_background.png")
        mono.resize((layer, layer), Image.LANCZOS).save(d / "ic_launcher_monochrome.png")
    any_dpi = RES / "mipmap-anydpi-v26"
    any_dpi.mkdir(exist_ok=True)
    (any_dpi / "ic_launcher.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
        '    <background android:drawable="@mipmap/ic_launcher_background"/>\n'
        '    <foreground android:drawable="@mipmap/ic_launcher_foreground"/>\n'
        '    <monochrome android:drawable="@mipmap/ic_launcher_monochrome"/>\n'
        "</adaptive-icon>\n",
        "utf-8",
    )
    print("icons written")


if __name__ == "__main__":
    main()
