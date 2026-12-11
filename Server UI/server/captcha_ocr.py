"""Offline captcha OCR (no API key, no quota): ddddocr's small ONNX model, run on the server.

NIC's new portals (Eprocure, MahaTenders, ETenders, Rajasthan) serve 6-character alphanumeric
captchas as a PNG with a *transparent* background, black letters and a few coloured noise pixels.
OCR engines read transparent pixels as black, so the image is first put on white and reduced to
its black glyph pixels; ddddocr then reads it in a few milliseconds.

``read(image_bytes)`` returns the text or None (engine unavailable, or not 4-8 letters/digits).
The result is only a guess: callers submit it and fall back to the AI provider / a person when the
portal rejects it.
"""

from __future__ import annotations

import io
import re
import threading

_lock = threading.Lock()
_engine = None
_engine_failed = False

_PLAUSIBLE = re.compile(r"^[A-Za-z0-9]{4,8}$")


def _get_engine():
    global _engine, _engine_failed
    if _engine is not None or _engine_failed:
        return _engine
    with _lock:
        if _engine is None and not _engine_failed:
            try:
                import ddddocr  # heavy import (onnxruntime); only on first use
                try:
                    _engine = ddddocr.DdddOcr(show_ad=False)
                except TypeError:  # older ddddocr without show_ad
                    _engine = ddddocr.DdddOcr()
            except Exception:
                _engine_failed = True
    return _engine


def available() -> bool:
    return _get_engine() is not None


def prepare(image_bytes: bytes) -> bytes:
    """Transparent/coloured captcha -> black glyphs on white (PNG bytes)."""
    from PIL import Image

    image = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    flat = Image.new("RGBA", image.size, (255, 255, 255, 255))
    flat.alpha_composite(image)
    rgb = flat.convert("RGB")
    out = Image.new("L", rgb.size, 255)
    src, dst = rgb.load(), out.load()
    for x in range(rgb.width):
        for y in range(rgb.height):
            r, g, b = src[x, y]
            if r < 80 and g < 80 and b < 80:  # the glyphs; coloured noise and background go white
                dst[x, y] = 0
    pad = 10  # a white margin; the model reads glyphs touching the edge noticeably worse
    canvas = Image.new("L", (out.width + 2 * pad, out.height + 2 * pad), 255)
    canvas.paste(out, (pad, pad))
    buf = io.BytesIO()
    canvas.save(buf, "PNG")
    return buf.getvalue()


def read(image_bytes: bytes):
    """Best-effort OCR of one captcha image. Returns the text or None."""
    if not image_bytes:
        return None
    engine = _get_engine()
    if engine is None:
        return None
    try:
        prepared = prepare(image_bytes)
    except Exception:
        prepared = image_bytes
    try:
        with _lock:  # one inference at a time; the model is tiny
            text = engine.classification(prepared)
    except Exception:
        return None
    # Letters and digits only: a reading with any other character (space, punctuation, a symbol
    # the model hallucinated) is rejected, not trimmed, so a half-read answer is never submitted.
    text = str(text or "").strip()
    return text if _PLAUSIBLE.match(text) else None
