"""
services/broadcast.py — copy one message to every user, politely.

Telegram allows ~30 messages per second. When it asks to slow down
(TelegramRetryAfter) the SAME user is retried after the requested pause, so
nobody is skipped. Users who blocked the bot are remembered.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional, Sequence

from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter

from database import AsyncSessionLocal, crud

logger = logging.getLogger(__name__)

_DELAY = 0.05            # ~20 messages / second
_MAX_TRIES = 5           # per user, for "slow down" answers
_PROGRESS_EVERY = 50

_running = False


@dataclass
class BroadcastResult:
    sent: int = 0
    failed: int = 0


def is_running() -> bool:
    return _running


async def _send_one(bot: Any, user_id: int, chat_id: int, message_id: int) -> bool:
    for _attempt in range(_MAX_TRIES):
        try:
            await bot.copy_message(chat_id=user_id, from_chat_id=chat_id, message_id=message_id)
            return True
        except TelegramRetryAfter as exc:
            logger.info("Broadcast: Telegram asked to wait %ss", exc.retry_after)
            await asyncio.sleep(exc.retry_after + 1)
        except TelegramForbiddenError:
            async with AsyncSessionLocal() as session:
                await crud.set_user_blocked(session, user_id)
            return False
        except Exception as exc:  # noqa: BLE001 - one bad chat must not stop the rest
            logger.debug("Broadcast to %s failed: %s", user_id, exc)
            return False
    return False


async def broadcast(
    bot: Any,
    user_ids: Sequence[int],
    chat_id: int,
    message_id: int,
    on_progress: Optional[Callable[[int, int, BroadcastResult], Awaitable[Any]]] = None,
) -> BroadcastResult:
    """Copy the message to `user_ids` one by one; raises if one already runs."""
    global _running
    if _running:
        raise RuntimeError("a broadcast is already running")
    _running = True
    result = BroadcastResult()
    try:
        for index, user_id in enumerate(user_ids, start=1):
            if await _send_one(bot, user_id, chat_id, message_id):
                result.sent += 1
            else:
                result.failed += 1
            if on_progress is not None and index % _PROGRESS_EVERY == 0:
                await on_progress(index, len(user_ids), result)
            await asyncio.sleep(_DELAY)
    finally:
        _running = False
    logger.info("Broadcast finished: %d sent, %d failed", result.sent, result.failed)
    return result


__all__ = ["BroadcastResult", "broadcast", "is_running"]
