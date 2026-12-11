"""Offline captcha OCR (no API key, no quota): ddddocr's small ONNX model, run on the server.

NIC's new portals (Eprocure, MahaTenders, ETenders, Rajasthan) serve 6-character alphanumeric
captchas as a PNG with a *transparent* background, black letters and a few coloured noise pixels.
OCR engines read transparent pixels as black, so the image is first put on white and reduced to
its black glyph pixels; ddddocr then reads it in a few milliseconds, decoded so that only
letters and digits can come out (``decode_alnum``).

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


ALNUM = frozenset("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")


def decode_alnum(frames, charset, positions=None):
    """CTC-decode the model's per-position scores so the answer can only contain letters and
    digits. ``frames`` is (positions x classes), ``charset[0]`` is the CTC blank. Where a symbol,
    space or non-Latin character would win a position, the best-scoring letter/digit is used
    instead (dropping it would shorten the answer); blanks and repeats collapse as usual."""
    import numpy as np

    letters = np.array([i for i, c in enumerate(charset) if c in ALNUM])
    picked = []
    for scores in frames:
        top = int(np.argmax(scores))
        if top != 0 and charset[top] not in ALNUM:
            top = int(letters[np.argmax(scores[letters])])
        picked.append(top)
    out, prev = [], None
    for frame, idx in enumerate(picked):
        if idx != prev and idx != 0:
            out.append(charset[idx])
            if positions is not None:
                positions.append(frame)
        prev = idx
    return "".join(out)


# ---------------------------------------------------------------------------
# Capital vs small letter from glyph height (setting captcha_ocr_case_fix)
# ---------------------------------------------------------------------------
# The portal font has a fixed baseline: capitals and digits start at about row 6 of the 30 px
# image, small letters without an ascender at row 10. For letters whose small form has no
# ascender, the top of the letter decides the case; b d f h k l t can't be told apart this way
# and are left alone. Fitted on 26 operator-confirmed captchas (2026-12-11).
CASE_BY_HEIGHT = frozenset("acegijmnopqrsuvwxyz")
CAP_MAX_TOP = 7          # top row <= 7: capital
SMALL_TOP = (9.5, 11)    # top row within this band: small letter; anything else: keep the OCR's case


def _glyph_mask(image_bytes):
    import numpy as np
    from PIL import Image

    a = np.array(Image.open(io.BytesIO(image_bytes)).convert("RGBA"))
    m = (a[:, :, 3] > 0) & (a[:, :, 0] < 80) & (a[:, :, 1] < 80) & (a[:, :, 2] < 80)
    # Noise squares are solid blocks of 4 px or more; letter strokes are about 2 px wide.
    core = np.zeros_like(m)
    h, w = m.shape
    for y in range(h - 3):
        for x in range(w - 3):
            if m[y:y + 4, x:x + 4].all():
                core[y:y + 4, x:x + 4] = True
    return m & ~core


def glyph_boxes(image_bytes):
    """Letter shapes as [(x0, x1, top)]: 8-connected components of >= 25 px after the noise
    strip, merged when they overlap horizontally."""
    m = _glyph_mask(image_bytes)
    h, w = m.shape
    seen = [[False] * w for _ in range(h)]
    boxes = []
    for y in range(h):
        for x in range(w):
            if not m[y, x] or seen[y][x]:
                continue
            stack, xs, ys = [(y, x)], [], []
            seen[y][x] = True
            while stack:
                cy, cx = stack.pop()
                xs.append(cx)
                ys.append(cy)
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        ny, nx = cy + dy, cx + dx
                        if 0 <= ny < h and 0 <= nx < w and m[ny, nx] and not seen[ny][nx]:
                            seen[ny][nx] = True
                            stack.append((ny, nx))
            if len(xs) >= 25:
                boxes.append([min(xs), max(xs), min(ys)])
    boxes.sort()
    merged = []
    for box in boxes:
        if merged and box[0] <= merged[-1][1] - 2:
            merged[-1][1] = max(merged[-1][1], box[1])
            merged[-1][2] = min(merged[-1][2], box[2])
        else:
            merged.append(box)
    return merged


def fix_case(text, image_bytes, positions, max_dist=8):
    """Re-case letters by glyph height. ``positions`` are the characters' x positions in the
    original image (from the model's frames); they are aligned to the letter shapes with one
    per-image shift, each character is snapped to its nearest shape, and a letter is changed only
    when its height is clearly capital or clearly small."""
    import numpy as np

    boxes = glyph_boxes(image_bytes)
    if not boxes or len(positions) != len(text):
        return text
    centres = np.array([(b[0] + b[1]) / 2 for b in boxes])
    shift = float(np.median([p - centres[np.argmin(abs(centres - p))] for p in positions]))
    out = []
    for ch, p in zip(text, positions):
        if ch.isalpha() and ch.lower() in CASE_BY_HEIGHT:
            d = abs(centres - (p - shift))
            i = int(np.argmin(d))
            if d[i] <= max_dist:
                top = boxes[i][2]
                if top <= CAP_MAX_TOP:
                    ch = ch.upper()
                elif SMALL_TOP[0] <= top <= SMALL_TOP[1]:
                    ch = ch.lower()
        out.append(ch)
    return "".join(out)


def _alnum_reading(engine, prepared: bytes, positions=None):
    """Run the ONNX model directly and decode with decode_alnum (ddddocr 1.6's own charset
    limit only deletes disallowed characters after choosing them). None if ddddocr's internals
    differ from 1.6.x, so read() falls back to the plain reading + strict filter."""
    from PIL import Image

    core = getattr(engine, "ocr_engine", None)
    if core is None or not hasattr(core, "_preprocess_image") or not hasattr(core, "session"):
        return None
    image = Image.open(io.BytesIO(prepared))
    array = core._preprocess_image(image, False)
    output = core.session.run(None, {core.session.get_inputs()[0].name: array})[0]
    frames = output[:, 0, :] if output.shape[1] == 1 else output[0]
    picked = [] if positions is not None else None
    text = decode_alnum(frames, core.charset_manager.get_charset(), picked)
    if positions is not None:
        # frame index -> x in the original image (prepare() adds a 10 px margin)
        positions.extend((f + 0.5) * image.width / len(frames) - 10 for f in picked)
    return text


def read(image_bytes: bytes, case_fix: bool = False):
    """Best-effort OCR of one captcha image. Returns letters and digits only, or None.
    ``case_fix``: re-case letters by glyph height (fix_case)."""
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
            positions = []
            try:
                text = _alnum_reading(engine, prepared, positions)
            except Exception:
                text = None
            if text and case_fix:
                try:
                    text = fix_case(text, image_bytes, positions)
                except Exception:
                    pass  # keep the plain reading
            if text is None:
                text = engine.classification(prepared)
    except Exception:
        return None
    # Letters and digits only: a reading with any other character (space, punctuation, a symbol
    # the model hallucinated) is rejected, not trimmed, so a half-read answer is never submitted.
    text = str(text or "").strip()
    return text if _PLAUSIBLE.match(text) else None
