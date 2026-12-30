"""The looping hourglass shown while something is being prepared."""

import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest

import utils.telegram as ut


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(ut, "_processing_sticker", None)
    monkeypatch.setattr(ut, "_next_lookup", 0.0)


def _message(**bot):
    return NS(bot=NS(**bot), answer=AsyncMock(return_value="text"),
              answer_sticker=AsyncMock(return_value="sticker"))


def _set():
    return AsyncMock(return_value=NS(stickers=[NS(emoji="🔥", file_id="X"), NS(emoji="⏳", file_id="H")]))


def test_sticker_is_sent_and_looked_up_once():
    message = _message(get_sticker_set=_set())

    async def twice():
        return [await ut.send_processing_message(message) for _ in range(2)]

    assert asyncio.run(twice()) == ["sticker", "sticker"]
    message.answer_sticker.assert_awaited_with("H")
    message.bot.get_sticker_set.assert_awaited_once()
    message.answer.assert_not_awaited()


def test_text_is_used_where_stickers_are_forbidden():
    message = _message(get_sticker_set=_set())
    message.answer_sticker.side_effect = TelegramBadRequest(method=None, message="not enough rights")
    assert asyncio.run(ut.send_processing_message(message)) == "text"
    message.answer.assert_awaited_once_with("⏳")


def test_failed_lookup_uses_text_and_is_not_repeated_at_once():
    message = _message(get_sticker_set=AsyncMock(side_effect=RuntimeError("down")))

    async def twice():
        return [await ut.send_processing_message(message) for _ in range(2)]

    assert asyncio.run(twice()) == ["text", "text"]
    message.bot.get_sticker_set.assert_awaited_once()
