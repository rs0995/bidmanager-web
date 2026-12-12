"""Captcha reading with a local vision LLM (Ollama on the operator's Mac, over Tailscale).

Tested 2026-12-11 on 42 operator-confirmed portal captchas: ``gemma4:12b`` read 24 exactly
(the on-server OCR with the capitals fix: 10), about 0.5 s each once loaded. The request below
is exactly the tested one -- the score only holds for this combination:

  * Ollama ``POST /api/generate`` with ``think: false``, ``temperature: 0``;
  * the captcha flattened onto white (the portals' PNGs are transparent) and enlarged 4x (LANCZOS);
  * the prompt in ``PROMPT``.

A guarded glyph-height correction fixes case on the native 30-pixel-high NIC images when all six
shapes match. On the same 42 labelled fixtures this raises exact answers from 24 to 29
without regressing a previously correct answer. Other fonts/sizes keep the model's case.

The model often separates characters with spaces, dots or colons, so the answer is reduced to
letters and digits; one with the wrong length (e.g. a stray word in front) is refused.

Settings (all in app_settings):
  captcha_llm_endpoint   Ollama base URL, e.g. http://100.89.202.113:11434  (empty = step off)
  captcha_llm_model      default gemma4:12b
  captcha_llm_attempts   tries before the on-server OCR, default 3
  captcha_llm_timeout_s  answer timeout, default 30 (a cold model load takes several seconds)
  captcha_answer_length  expected captcha length, default 6 (0 = any 4-8)

When the endpoint cannot be reached the step is skipped for ``_COOLDOWN_S`` so captchas don't
spend their tries waiting for a sleeping or offline Mac.
"""

from __future__ import annotations

import base64
import io
import re
import threading
import time

import requests

PROMPT = ("This image is a CAPTCHA. Reply with only the characters shown, exactly as written "
          "(letters and digits, case-sensitive), nothing else.")
DEFAULT_MODEL = "gemma4:12b"
KEEP_ALIVE = "15m"        # the Mac's 16 GB is shared with other local models: don't pin forever
_CONNECT_TIMEOUT_S = 4
_COOLDOWN_S = 300

_lock = threading.Lock()
_down_until = 0.0


def available_now() -> bool:
    return time.time() >= _down_until


def _mark_down():
    global _down_until
    with _lock:
        _down_until = time.time() + _COOLDOWN_S


def prepare(image_bytes: bytes) -> bytes:
    """Transparent captcha -> RGB on white, 4x (LANCZOS), PNG bytes."""
    from PIL import Image

    image = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    flat = Image.new("RGBA", image.size, (255, 255, 255, 255))
    flat.alpha_composite(image)
    big = flat.convert("RGB").resize((image.width * 4, image.height * 4), Image.LANCZOS)
    buf = io.BytesIO()
    big.save(buf, "PNG")
    return buf.getvalue()


def clean_answer(text, expected_length: int = 6):
    """Letters and digits only, of the expected length (4-8 when ``expected_length`` is 0)."""
    answer = re.sub(r"[^A-Za-z0-9]", "", str(text or ""))
    if expected_length:
        return answer if len(answer) == int(expected_length) else None
    return answer if 4 <= len(answer) <= 8 else None


def correct_case(text: str, image_bytes: bytes) -> str:
    """Correct case only for the measured NIC font with six unambiguous shapes.

    Never guess missing characters or alter digits. If segmentation/dependencies fail,
    preserve Gemma's reading so the portal remains the final acceptance check.
    """
    try:
        from PIL import Image
        import captcha_ocr

        width, height = Image.open(io.BytesIO(image_bytes)).size
        if len(text) != 6 or height != 30 or not 100 <= width <= 160:
            return text
        boxes = captcha_ocr.glyph_boxes(image_bytes)
        if len(boxes) != len(text):
            return text
        positions = [(x0 + x1) / 2 for x0, x1, _ in boxes]
        return captcha_ocr.fix_case(text, image_bytes, positions)
    except Exception:
        return text


def read(image_bytes: bytes, endpoint: str, model: str = DEFAULT_MODEL, timeout_s: float = 30,
         expected_length: int = 6):
    """(answer or None, note). ``note`` says why there is no answer (for the job log)."""
    endpoint = str(endpoint or "").strip().rstrip("/")
    if not endpoint:
        return None, "not configured"
    if not available_now():
        return None, "skipped: the local LLM was unreachable a moment ago"
    try:
        body = {
            "model": model or DEFAULT_MODEL,
            "prompt": PROMPT,
            "images": [base64.b64encode(prepare(image_bytes)).decode("ascii")],
            "stream": False,
            "think": False,
            "keep_alive": KEEP_ALIVE,
            "options": {"temperature": 0},
        }
        response = requests.post(f"{endpoint}/api/generate", json=body,
                                 timeout=(_CONNECT_TIMEOUT_S, max(5.0, float(timeout_s))))
    except (requests.ConnectionError, requests.Timeout) as exc:
        _mark_down()
        return None, f"unreachable ({exc.__class__.__name__}); skipping it for {_COOLDOWN_S // 60} min"
    except Exception as exc:
        return None, f"error: {exc}"
    if response.status_code != 200:
        return None, f"HTTP {response.status_code}"
    try:
        raw = str(response.json().get("response") or "")
    except ValueError:
        return None, "unreadable reply"
    answer = clean_answer(raw, expected_length)
    if answer is None:
        return None, f"answer {raw.strip()[:30]!r} is not a {expected_length or '4-8'}-character code"
    return correct_case(answer, image_bytes), ""
