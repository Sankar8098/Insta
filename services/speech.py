"""
services/speech.py — turn a short voice message into text.

Used when a user *says* what they want ("Yulduz", "Shohruhxon Bevafo")
instead of typing it: the transcript becomes an ordinary music search.

Backend: Gemini API (generateContent with the voice note as inline
audio/ogg; the owner's AI Studio key in GEMINI_API_KEY, sent in the
x-goog-api-key header; unset = feature off). Model: GEMINI_MODEL
(default gemini-3.1-flash-lite). Gemini hears Uzbek, Russian and English.

Cost / quota control:
  * only the first MAX_SECONDS of audio are sent (voice queries are short);
  * at most SPEECH_DAILY_LIMIT requests a day (persisted in the bot_state
    table, so restarts do not reset it); past it voice notes go to Shazam only;
  * repeated errors (key revoked, billing off) pause the feature for a while.

Everything fails soft: any error, timeout or empty answer returns None and
the caller keeps the old behaviour. Audio is converted in memory, never stored.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import time
from datetime import date
from pathlib import Path
from typing import Optional

import aiohttp

from config import settings
from database import AsyncSessionLocal
from database import crud
from services.audio_utils import _resolve_exe, ffmpeg_available

logger = logging.getLogger(__name__)

MAX_SECONDS = 15                 # longer voice notes are songs, not queries
DAILY_LIMIT = int(os.getenv("SPEECH_DAILY_LIMIT", "150") or 0)
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite") or "gemini-3.1-flash-lite"
_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
_TIMEOUT = aiohttp.ClientTimeout(total=15)
_FFMPEG_TIMEOUT = 20
_STATE_KEY = "speech_usage"      # "YYYY-MM-DD:count"

_LANG_NAMES = {"uz": "Uzbek", "ru": "Russian", "en": "English"}

_PROMPT = (
    "This is a short voice message sent to a music bot. The speaker names a "
    "singer and/or a song. Transcribe exactly what is said, in the language "
    "and script it is spoken in (the user's bot language is {lang}; Uzbek in "
    "Latin script). Write names with normal capitalization. Reply with the "
    "transcription only: no quotes, no explanations. If nothing intelligible "
    "is said (silence, noise or music), reply with an empty answer."
)

# After repeated failures stop calling for a while (and log it once).
_FAIL_LIMIT = 5
_PAUSE_SECONDS = 30 * 60
_failures = 0
_paused_until = 0.0
_usage_lock = asyncio.Lock()


def enabled() -> bool:
    """True when speech recognition is configured and not paused."""
    return bool(settings.gemini_api_key) and time.monotonic() >= _paused_until


async def _take_quota() -> bool:
    """Count one request against today's limit; False when it is used up."""
    if DAILY_LIMIT <= 0:
        return True
    today = date.today().isoformat()
    async with _usage_lock:
        try:
            async with AsyncSessionLocal() as session:
                raw = await crud.get_state(session, _STATE_KEY) or ""
                day, _sep, count = raw.partition(":")
                used = int(count) if day == today and count.isdigit() else 0
                if used >= DAILY_LIMIT:
                    return False
                await crud.set_state(session, _STATE_KEY, f"{today}:{used + 1}")
                if used + 1 == DAILY_LIMIT:
                    logger.warning("speech: daily limit of %d requests reached", DAILY_LIMIT)
                return True
        except Exception:  # noqa: BLE001 - never block on bookkeeping
            logger.exception("speech: usage counter failed")
            return True


async def _to_ogg(path: Path) -> Optional[bytes]:
    """First MAX_SECONDS of `path` as mono Ogg/Opus bytes (stdout, no file)."""
    if not ffmpeg_available():
        return None
    # Telegram voice notes are Opus already: copy it (no re-encode), and
    # re-encode only other inputs.
    for codec in (["-c:a", "copy"], ["-ac", "1", "-c:a", "libopus", "-b:a", "24k"]):
        process = await asyncio.create_subprocess_exec(
            _resolve_exe("ffmpeg"), "-hide_banner", "-loglevel", "error",
            "-i", str(path), "-t", str(MAX_SECONDS), "-vn", *codec, "-f", "ogg", "pipe:1",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            data, err = await asyncio.wait_for(process.communicate(), timeout=_FFMPEG_TIMEOUT)
        except asyncio.TimeoutError:
            process.kill()
            await process.communicate()
            logger.warning("speech: ffmpeg timed out")
            return None
        if process.returncode == 0 and data:
            return data
        logger.info("speech: ffmpeg %s failed: %s", codec[1], err.decode(errors="ignore")[-200:])
    return None


def _gemini_text(payload: dict) -> str:
    """Text of the first candidate (all its text parts), or ""."""
    for cand in payload.get("candidates") or []:
        parts = (cand.get("content") or {}).get("parts") or []
        text = " ".join(str(p.get("text") or "") for p in parts if not p.get("thought"))
        text = " ".join(text.split()).strip(" \"'«»“”.")
        if text:
            return text
    return ""


async def transcribe(path: Path, language: str = "uz") -> Optional[str]:
    """
    Text spoken in `path`, or None (not configured, limit reached, nothing
    heard, any error).

    Args:
        path: audio / voice file (any format ffmpeg reads).
        language: the user's bot language (uz / ru / en).
    """
    global _failures, _paused_until
    if not enabled():
        return None
    audio = await _to_ogg(path)
    if not audio:
        return None
    if not await _take_quota():
        return None

    body = {
        "contents": [{
            "role": "user",
            "parts": [
                {"text": _PROMPT.format(lang=_LANG_NAMES.get(language, "Uzbek"))},
                {"inline_data": {"mime_type": "audio/ogg",
                                 "data": base64.b64encode(audio).decode("ascii")}},
            ],
        }],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 64},
    }
    started = time.monotonic()
    try:
        async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
            async with session.post(
                _ENDPOINT.format(model=MODEL),
                headers={"x-goog-api-key": settings.gemini_api_key},
                json=body,
            ) as resp:
                payload = await resp.json(content_type=None)
                if resp.status != 200:
                    error = (payload or {}).get("error", {})
                    raise RuntimeError(f"HTTP {resp.status} {error.get('status', '')}: "
                                       f"{str(error.get('message', ''))[:300]}")
    except Exception as exc:  # noqa: BLE001 - fail soft
        _failures += 1
        logger.warning("speech: request failed (%s/%s): %s", _failures, _FAIL_LIMIT, exc)
        if _failures >= _FAIL_LIMIT:
            _failures = 0
            _paused_until = time.monotonic() + _PAUSE_SECONDS
            logger.error("speech: paused for %d min after repeated failures",
                         _PAUSE_SECONDS // 60)
        return None

    _failures = 0
    text = _gemini_text(payload or {})
    logger.info("speech: %r (%s, %.1fs)", text, MODEL, time.monotonic() - started)
    return text[:100] or None


__all__ = ["transcribe", "enabled", "MAX_SECONDS"]
