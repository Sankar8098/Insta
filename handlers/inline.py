"""
handlers/inline.py — inline mode: "@bot song name" in ANY chat.

  * Songs already in the media cache are returned as real audio
    (InlineQueryResultCachedAudio) — the user sends them in one tap.
  * Other search hits are returned as articles: a short message with the
    YouTube link and a "📥 Download" button that deep-links into the bot
    (t.me/<bot>?start=yt_<video_id>); handlers/start.py downloads it there.
  * Empty query -> a "📨 Send the bot" card first (a short pitch + an "Open
    the bot" button carrying the sender's own ref_ invite link, so friends
    who join that way count in /invite), then this week's most downloaded
    songs (all cached).

Requires inline mode to be enabled for the bot in @BotFather (/setinline).
"""

from __future__ import annotations

import logging
from typing import Any

from aiogram import Router
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InlineQueryResultCachedAudio,
    InputTextMessageContent,
    LinkPreviewOptions,
)

from config import settings
from database import AsyncSessionLocal, crud
from handlers.referral import invite_link
from handlers.search import SearchFailed, search_songs
from middlewares.i18n import resolve_language, translator
from utils.url_utils import extract_youtube_video_id

logger = logging.getLogger(__name__)

router: Router = Router(name="inline")

_MAX_RESULTS = 15
_CACHE_TIME = 300  # seconds Telegram may cache identical queries


def _fmt(seconds: Any) -> str:
    s = int(seconds or 0)
    return f"{s // 60}:{s % 60:02d}" if s else ""


def _bot() -> str:
    return (settings.bot_username or "").lstrip("@")


def _download_button(lang: str, video_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text=translator.t(lang, "inline_download_btn"),
            url=f"https://t.me/{_bot()}?start=yt_{video_id}",
        )
    ]])


def _share_card(lang: str, user_id: int | None) -> InlineQueryResultArticle:
    """The "send this bot to a friend" result shown for an empty query."""
    link = invite_link(user_id) if user_id else f"https://t.me/{_bot()}"
    return InlineQueryResultArticle(
        id="share",
        title=translator.t(lang, "inline_share_title"),
        description=translator.t(lang, "inline_share_desc"),
        input_message_content=InputTextMessageContent(
            message_text=translator.t(lang, "inline_share_text", bot=_bot()),
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=translator.t(lang, "inline_share_button"), url=link)
        ]]),
    )


def _cached_audio(row: Any, lang: str, result_id: str) -> InlineQueryResultCachedAudio:
    return InlineQueryResultCachedAudio(
        id=result_id[:64],
        audio_file_id=row.file_id,
        caption=translator.t(lang, "caption_audio", bot=_bot()),
    )


@router.inline_query()
async def inline_search(query: InlineQuery) -> None:
    """Answer an inline query with cached audio first, then search hits."""
    user_id = query.from_user.id if query.from_user else None
    lang = await resolve_language(user_id)
    text = (query.query or "").strip()
    empty = len(text) < 2
    # The share card is built first and outside the try: it needs no DB, so
    # it is shown even when the chart lookup below fails.
    results: list[Any] = [_share_card(lang, user_id)] if empty else []

    try:
        if empty:
            # Empty query: the week's chart (only cached songs can be sent).
            async with AsyncSessionLocal() as session:
                top = await crud.top_audio(session, days=7, limit=_MAX_RESULTS)
                cache = await crud.get_cached_audio_map(session, [u for u, _t, _n in top])
            for url, _title, _n in top:
                row = cache.get(url)
                if row is not None:
                    results.append(_cached_audio(row, lang, f"top{row.id}"))
        else:
            try:
                hits = await search_songs(text, limit=_MAX_RESULTS)
            except SearchFailed:
                hits = []
            async with AsyncSessionLocal() as session:
                cache = await crud.get_cached_audio_map(session, [h["url"] for h in hits])

            cached, articles = [], []
            for hit in hits:
                video_id = extract_youtube_video_id(hit["url"])
                if not video_id:
                    continue
                row = cache.get(hit["url"])
                if row is not None:
                    cached.append(_cached_audio(row, lang, f"c{row.id}"))
                    continue
                desc = " · ".join(p for p in (hit.get("uploader"), _fmt(hit.get("duration"))) if p)
                articles.append(InlineQueryResultArticle(
                    id=f"yt{video_id}",
                    title=f"🎵 {hit['title']}"[:256],
                    description=desc or None,
                    thumbnail_url=f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg",
                    input_message_content=InputTextMessageContent(
                        message_text=f"🎵 {hit['title']}\n{hit['url']}",
                    ),
                    reply_markup=_download_button(lang, video_id),
                ))
            results = cached + articles
    except Exception:  # noqa: BLE001 - an inline answer must never crash
        logger.exception("Inline query failed for %r", text)

    try:
        await query.answer(
            results[:50],
            cache_time=_CACHE_TIME,
            # The share card carries the sender's own invite link.
            is_personal=empty,
            button=None,
        )
    except Exception:  # noqa: BLE001 - query expired while searching
        logger.debug("Inline answer failed", exc_info=True)


__all__ = ["router"]
