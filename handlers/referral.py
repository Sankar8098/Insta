"""
handlers/referral.py — invite friends.

    /invite        the user's personal link t.me/<bot>?start=ref_<user_id>,
                   how many friends joined through it, and a share button.

A friend who opens the link is credited to the inviter only on their first
visit (before they pick a language; see crud.set_referrer), and the inviter
gets a short "your friend joined" note in their own language.
"""

from __future__ import annotations

import logging
from typing import Callable
from urllib.parse import urlencode

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import settings
from database import AsyncSessionLocal, crud
from middlewares.i18n import resolve_language, translator
from utils.telegram import user_id_of

logger = logging.getLogger(__name__)

router = Router(name="referral")


def invite_link(user_id: int) -> str:
    return f"https://t.me/{(settings.bot_username or '').lstrip('@')}?start=ref_{user_id}"


async def register_referral(message: Message, referrer_id: int) -> None:
    """Credit the inviter for a first-time visitor and tell them (best effort)."""
    if message.from_user is None:
        return
    try:
        async with AsyncSessionLocal() as session:
            saved = await crud.set_referrer(session, user_id_of(message), referrer_id)
            count = await crud.count_referrals(session, referrer_id) if saved else 0
    except Exception:  # noqa: BLE001 - never break /start
        logger.exception("Referral save failed (%s -> %s)", referrer_id, user_id_of(message))
        return
    if not saved:
        return
    logger.info("Referral: %s invited %s (total %d)", referrer_id, user_id_of(message), count)
    try:
        language = await resolve_language(referrer_id)
        name = (message.from_user.first_name or "").strip()[:64] or "—"
        await message.bot.send_message(
            referrer_id,
            translator.t(language, "referral_joined", name=name, count=count),
            parse_mode=None,
        )
    except TelegramAPIError as exc:   # inviter blocked the bot, etc.
        logger.info("Referral note to %s not sent: %s", referrer_id, exc)


@router.message(Command("invite"))
async def cmd_invite(message: Message, _: Callable[..., str]) -> None:
    """Personal invite link + number of friends who joined through it."""
    user_id = user_id_of(message)
    try:
        async with AsyncSessionLocal() as session:
            count = await crud.count_referrals(session, user_id)
    except Exception:  # noqa: BLE001
        logger.exception("Referral count failed for %s", user_id)
        count = 0
    link = invite_link(user_id)
    share_url = "https://t.me/share/url?" + urlencode(
        {"url": link, "text": _("referral_share_text")}
    )
    await message.answer(
        _("referral_text", link=link, count=count),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=_("referral_share_button"), url=share_url),
        ]]),
        parse_mode=None,
        disable_web_page_preview=True,
    )


__all__ = ["router", "register_referral", "invite_link"]
