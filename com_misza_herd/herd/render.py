"""Static 144 px artwork, downsampled by StreamController for the deck."""

from __future__ import annotations

import os
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from .dashboard import Tile

SIZE = 144
SURFACE = "#10141a"
ALERT = "#ff6433"
INK = "#14181d"
# Body, status band, band lettering. Brightness also distinguishes RUN from IDLE.
AGENT_PALETTE = {
    "blocked": (ALERT, "#481610", "#ffffff"),
    "done": (SURFACE, "#f0d47a", INK),
    "working": ("#092635", "#39daff", INK),
    "idle": (SURFACE, "#303942", "#d1dae3"),
}
UNKNOWN_PALETTE = (SURFACE, "#c2cfde", INK)
NAV_FACES = {
    "home": "#593888",
    "prev_agents": "#204879",
    "next_agents": "#204879",
    "next_hosts": "#175952",
}
HOST_FACES = ("#24486b", "#165241", "#663551", "#41416c", "#574321", "#29575b")

KIND_COLORS = {
    "pi": (244, 114, 182),
    "claude": (224, 145, 90),
    "codex": (52, 211, 153),
    "gemini": (96, 165, 250),
    "cursor": (167, 139, 250),
    "devin": (251, 191, 36),
    "agy": (236, 72, 153),
    "cline": (45, 212, 191),
    "omp": (248, 79, 204),
    "mastracode": (251, 113, 133),
    "opencode": (59, 130, 246),
    "copilot": (192, 132, 252),
    "kimi": (253, 224, 71),
    "kiro": (251, 146, 60),
    "droid": (74, 222, 128),
    "amp": (232, 121, 249),
    "grok": (226, 232, 240),
    "hermes": (163, 230, 53),
    "kilo": (252, 165, 165),
    "qodercli": (125, 211, 252),
    "qwen": (129, 140, 248),
    "maki": (253, 164, 175),
}
FONTS = [
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/liberation/LiberationSans-Bold.ttf",
]

@lru_cache(maxsize=16)
def _font(size: int):
    for path in FONTS:
        if os.path.isfile(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _label(draw, text, y, size, color, *, width=130):
    """Keep the text inside the hardware key even for unbroken project/host names."""
    text = text[:48]  # No 72 px key can fit more; bound font shaping on external labels.
    for point in range(size, 17, -2):
        font = _font(point)
        if draw.textlength(text, font=font) <= width:
            break
    else:
        font = _font(18)
        if draw.textlength(text, font=font) > width:
            while text and draw.textlength(text + "…", font=font) > width:
                text = text[:-1]
            text += "…"
    draw.text((SIZE // 2, y), text, font=font, anchor="mm", fill=color)


def _navigation_icon(draw, role, ink):
    if role == "home":
        for x in (51, 76):
            for y in (10, 35):
                draw.rectangle((x, y, x + 17, y + 17), fill=ink)
    elif role == "next_hosts":
        # A stack of pages, not the Next agent arrow.
        draw.line(((44, 40), (44, 10), (83, 10)), fill=ink, width=5)
        draw.line(((52, 48), (52, 18), (91, 18)), fill=ink, width=5)
        draw.rectangle((60, 26, 100, 54), outline=ink, width=5)
    elif role == "switch":
        draw.ellipse((54, 14, 90, 50), outline=ink, width=5)
        draw.ellipse((67, 27, 77, 37), fill=ink)
        for line in ((72, 7, 72, 18), (72, 46, 72, 57), (47, 32, 58, 32), (86, 32, 97, 32)):
            draw.line(line, fill=ink, width=5)
    elif role == "machine":
        for y in (13, 36):
            draw.rounded_rectangle((45, y, 99, y + 17), radius=3, outline=ink, width=4)
            draw.rectangle((84, y + 6, 90, y + 11), fill=ink)
    else:
        dx = -1 if role == "prev_agents" else 1
        arrow = ((-29, -5), (4, -5), (4, -20), (31, 0), (4, 20), (4, 5), (-29, 5))
        draw.polygon([(72 + dx * x, 32 + y) for x, y in arrow], fill=ink)


def _render_navigation(tile, face):
    image = Image.new("RGBA", (SIZE, SIZE), face)
    draw = ImageDraw.Draw(image)
    ink = "#ffffff"
    _navigation_icon(draw, tile.role, ink)
    if tile.machine_number:
        draw.text((6, 5), str(tile.machine_number), font=_font(23), fill=ink)
        if tile.selected:
            draw.line(((112, 21), (119, 28), (135, 11)), fill=ink, width=5)
    _label(draw, tile.title, 80, 32, ink)
    waiting = tile.status == "blocked"
    draw.rectangle((0, 105, SIZE, SIZE), fill=ALERT if waiting else SURFACE)
    _label(draw, tile.detail, 124, 22, INK if waiting else "#e2e8ef")
    return image


def render(tile: Tile) -> Image.Image:
    if tile.role in ("machine", "switch"):
        face = "#343a42" if tile.offline else HOST_FACES[(tile.machine_number - 1) % len(HOST_FACES)]
        return _render_navigation(tile, face)
    if tile.role in NAV_FACES:
        return _render_navigation(tile, NAV_FACES[tile.role])
    body, band, band_ink = AGENT_PALETTE.get(tile.status, UNKNOWN_PALETTE)
    background = body if tile.role == "agent" else "#000000" if tile.role == "empty" else SURFACE
    image = Image.new("RGBA", (SIZE, SIZE), background)
    if tile.role == "empty":
        return image
    draw = ImageDraw.Draw(image)
    if tile.role == "agent":
        detail_ink = "#c2cfde"
        if tile.status == "blocked":
            accent = detail_ink = INK
        elif tile.status == "idle":
            accent = "#a3afb9"
        else:
            accent = KIND_COLORS.get(tile.kind, (226, 232, 240))
        draw.rectangle((0, 0, SIZE, 34), fill=band)
        # Preserve the state word when a host label needs abbreviating.
        host, sep, state = tile.header.rpartition(" · ")
        if sep:
            host = host[:48]
            font = _font(18)
            room = SIZE - 14 - draw.textlength(sep + state, font=font)
            if draw.textlength(host, font=font) > room:
                while host and draw.textlength(host + "…", font=font) > room:
                    host = host[:-1]
                host += "…"
        _label(draw, host + sep + state, 17, 22, band_ink)
        name = " ".join(tile.title.replace("_", " ").split())
        if len(name) > 10:
            split = min((i for i in range(1, len(name)) if name[i - 1] in " -/"),
                        key=lambda i: abs(i - len(name) / 2), default=(len(name) + 1) // 2)
            _label(draw, name[:split].strip(), 62, 30, accent)
            _label(draw, name[split:].strip(), 89, 30, accent)
        else:
            _label(draw, name, 76, 32, accent)
        _label(draw, tile.detail, 122, 22, detail_ink)
    else:
        _label(draw, tile.title, 74, 30, "#d7dce3")
        _label(draw, tile.detail, 117, 22, "#acb6c3")
    return image
