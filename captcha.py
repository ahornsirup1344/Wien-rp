"""Erzeugt schöne Captcha-Bilder im Wien-RP-Look (Lila-Nacht, Pinsel-Optik)."""
import io
import math
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# Ohne leicht verwechselbare Zeichen (0/O, 1/I/L).
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 5

WIDTH, HEIGHT = 520, 190
_rng = random.SystemRandom()

_TEXT_COLORS = [
    (255, 255, 255),
    (235, 220, 255),
    (255, 205, 235),
    (205, 225, 255),
    (255, 230, 200),
]
_LINE_COLORS = [(170, 90, 255), (255, 80, 160), (120, 80, 255), (255, 255, 255)]


def random_code(length: int = CODE_LENGTH) -> str:
    return "".join(_rng.choice(ALPHABET) for _ in range(length))


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size)


def _background() -> Image.Image:
    img = Image.new("RGB", (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(img)
    top, bottom = (22, 8, 48), (78, 24, 140)
    for y in range(HEIGHT):
        t = y / (HEIGHT - 1)
        draw.line(
            [(0, y), (WIDTH, y)],
            fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)),
        )
    # Weiche Lichtflecken
    glow = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    for _ in range(4):
        x, y = _rng.randint(0, WIDTH), _rng.randint(0, HEIGHT)
        r = _rng.randint(40, 90)
        gdraw.ellipse([x - r, y - r, x + r, y + r], fill=(60, 20, 110))
    glow = glow.filter(ImageFilter.GaussianBlur(40))
    return Image.blend(img, Image.composite(glow, img, Image.new("L", img.size, 255)), 0.5)


def _noise(img: Image.Image) -> None:
    draw = ImageDraw.Draw(img)
    for _ in range(520):
        x, y = _rng.randint(0, WIDTH - 1), _rng.randint(0, HEIGHT - 1)
        c = _rng.choice(_LINE_COLORS)
        draw.point((x, y), fill=c)
    for _ in range(26):
        x, y = _rng.randint(0, WIDTH), _rng.randint(0, HEIGHT)
        r = _rng.randint(1, 3)
        draw.ellipse([x - r, y - r, x + r, y + r], outline=_rng.choice(_LINE_COLORS))


def _wavy_lines(img: Image.Image, count: int = 4) -> None:
    draw = ImageDraw.Draw(img)
    for _ in range(count):
        color = _rng.choice(_LINE_COLORS)
        amp = _rng.randint(8, 26)
        freq = _rng.uniform(0.012, 0.03)
        phase = _rng.uniform(0, math.tau)
        base = _rng.randint(30, HEIGHT - 30)
        pts = [(x, base + amp * math.sin(x * freq + phase)) for x in range(0, WIDTH + 6, 6)]
        draw.line(pts, fill=color, width=_rng.randint(2, 3))


def _draw_char(ch: str, size: int) -> Image.Image:
    layer = Image.new("RGBA", (size * 2, size * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    font = _font(size)
    color = _rng.choice(_TEXT_COLORS)
    # Schatten + Kontur für die kräftige Pinsel-Optik
    draw.text((size, size), ch, font=font, anchor="mm", fill=(20, 0, 50, 255), stroke_width=6)
    draw.text((size, size), ch, font=font, anchor="mm", fill=color + (255,), stroke_width=3,
              stroke_fill=color + (255,))
    layer = layer.rotate(_rng.uniform(-26, 26), resample=Image.BICUBIC, expand=False)
    return layer


def _warp(img: Image.Image) -> Image.Image:
    """Leichte Wellenverzerrung, spaltenweise."""
    out = Image.new("RGB", img.size)
    amp = _rng.uniform(3, 6)
    freq = _rng.uniform(0.02, 0.04)
    phase = _rng.uniform(0, math.tau)
    for x in range(WIDTH):
        offset = int(amp * math.sin(x * freq + phase))
        out.paste(img.crop((x, 0, x + 1, HEIGHT)), (x, offset))
    return out


def generate(code: str) -> bytes:
    """Gibt das Captcha für `code` als PNG-Bytes zurück."""
    img = _background()
    _wavy_lines(img, 2)  # Linien hinter dem Text

    size = 92
    step = (WIDTH - 90) / len(code)
    for i, ch in enumerate(code):
        layer = _draw_char(ch, size)
        cx = int(55 + step * i + step / 2 + _rng.randint(-6, 6))
        cy = HEIGHT // 2 + _rng.randint(-14, 14)
        img.paste(layer, (cx - size, cy - size), layer)

    img = _warp(img)
    _wavy_lines(img, 3)  # Linien über dem Text
    _noise(img)

    # Dezenter Rahmen
    ImageDraw.Draw(img).rectangle([0, 0, WIDTH - 1, HEIGHT - 1], outline=(140, 80, 230), width=3)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
