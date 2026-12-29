"""Download -> send -> record: playlists, quality cache, timeouts, failures."""

import asyncio
import io
import threading
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter

import handlers.download as hd
from middlewares import user_check
from services import broadcast as bc
from services import task_manager as tm
from services.downloader import Downloader, DownloadResult

URL = "https://youtu.be/dQw4w9WgXcQ"


def tr(key, **_kw):
    return key


class _Session:
    async def __aenter__(self): return self
    async def __aexit__(self, *_a): return False


@pytest.fixture
def env(monkeypatch, tmp_path):
    """handlers.download with the database, Telegram and yt-dlp faked."""
    file = tmp_path / "clip.mp4"
    file.write_bytes(b"x")
    result = DownloadResult(file_path=file, platform="youtube", content_type="video",
                            title="T", height=240, filesize=1)
    crud = MagicMock()
    for name in ("create_download", "finish_download", "save_cached_media", "set_user_blocked"):
        setattr(crud, name, AsyncMock(return_value=NS(id=7)))
    crud.get_cached_media = AsyncMock(return_value=None)
    sent = NS(video=NS(file_id="F"), audio=None, document=None, photo=None)
    monkeypatch.setattr(hd, "crud", crud)
    monkeypatch.setattr(hd, "AsyncSessionLocal", _Session)
    monkeypatch.setattr(hd, "_link_ref", AsyncMock(return_value=1))
    monkeypatch.setattr(hd, "_send_file", AsyncMock(return_value=sent))
    monkeypatch.setattr(hd, "safe_send", AsyncMock())
    monkeypatch.setattr(hd, "safe_delete", AsyncMock())
    monkeypatch.setattr(hd.downloader, "download", AsyncMock(return_value=result))
    tm._user_windows.clear()
    return NS(crud=crud, file=file, result=result)


def _statuses(env):
    return [c.kwargs["status"] for c in env.crud.finish_download.await_args_list]


def _single(quality=None):
    return hd._perform_download(MagicMock(), tr, URL, "youtube", False, MagicMock(), "T",
                                user_id=5, quality=quality)


def test_playlist_item_is_done_cached_and_cleaned(env):
    ok = asyncio.run(hd._perform_bulk_item(MagicMock(), tr, URL, "youtube", False, "T", user_id=5))
    assert ok is True
    assert _statuses(env) == ["done"]
    assert env.crud.save_cached_media.await_args.args[3] == "video"
    assert not env.file.exists()


def test_playlist_item_that_cannot_be_sent_is_failed(env, monkeypatch):
    monkeypatch.setattr(hd, "_send_file", AsyncMock(side_effect=RuntimeError("x")))
    ok = asyncio.run(hd._perform_bulk_item(MagicMock(), tr, URL, "youtube", False, "T", user_id=5))
    assert ok is False and _statuses(env) == ["failed"] and not env.file.exists()


@pytest.mark.parametrize("quality,expected", [("240", "video_240"), (None, "video")])
def test_picked_quality_has_its_own_cache_entry(env, quality, expected):
    asyncio.run(_single(quality))
    assert env.crud.get_cached_media.await_args.args[2] == expected
    assert env.crud.save_cached_media.await_args.args[3] == expected


def test_lower_quality_than_picked_is_announced(env):
    asyncio.run(_single("720"))
    assert "quality_downgraded" in [c.args[1] for c in hd.safe_send.await_args_list]


def test_unexpected_send_error_closes_record_and_files(env, monkeypatch):
    monkeypatch.setattr(hd, "_send_file", AsyncMock(side_effect=RuntimeError("x")))
    with pytest.raises(RuntimeError):
        asyncio.run(_single())
    assert _statuses(env) == ["failed"] and not env.file.exists()


def test_playlist_uses_up_the_rate_limit(env, monkeypatch):
    item = AsyncMock(return_value=True)
    monkeypatch.setattr(hd, "_perform_bulk_item", item)
    items = [[URL, "a"]] * 10

    async def run():
        for _ in range(2):
            await hd._multi_download_background(MagicMock(answer=AsyncMock()), tr, items, "youtube", True, user_id=5)
    asyncio.run(run())
    assert item.await_count == 10            # the second playlist was refused
    assert not tm.check_rate_limit(5)
    assert tm.check_rate_limit(5, bucket=tm.MEDIA)  # Shazam has its own budget


def test_timeout_stops_the_thread_and_deletes_its_files(monkeypatch, tmp_path):
    d = Downloader(max_concurrent=1)
    d._out_dir = tmp_path
    ended = threading.Event()

    def slow(_url, opts):
        part = opts["outtmpl"].replace("%(ext)s", "mp4.part")
        open(part, "wb").close()
        try:
            for _ in range(500):
                time.sleep(0.01)
                opts["progress_hooks"][0]({})
        finally:
            ended.set()

    monkeypatch.setattr(d, "_run_download_with_fallback", slow)

    async def run():
        with pytest.raises(asyncio.TimeoutError):
            await d.download("https://www.tiktok.com/@a/video/1", "tiktok", as_audio=True, timeout=0.1)
        assert d._semaphore.locked()         # the slot is held while the thread lives
        for _ in range(200):
            if not d._semaphore.locked():
                break
            await asyncio.sleep(0.01)
        assert not d._semaphore.locked()
    asyncio.run(run())
    assert ended.is_set() and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("chat,clears", [("private", True), ("group", False)])
def test_user_who_unblocked_the_bot_is_served_again(monkeypatch, chat, clears):
    db_user = NS(is_banned=0, is_blocked=1)
    crud = MagicMock(get_or_create_user=AsyncMock(return_value=(db_user, False)),
                     set_user_blocked=AsyncMock())
    monkeypatch.setattr(user_check, "crud", crud)
    monkeypatch.setattr(user_check, "AsyncSessionLocal", _Session)
    user_check._user_cache.clear()
    handler = AsyncMock()
    event = NS(from_user=NS(id=9, is_bot=False, username="u", full_name="U"), chat=NS(type=chat))
    asyncio.run(user_check.UserCheckMiddleware()(handler, event, {}))
    handler.assert_awaited_once()
    assert crud.set_user_blocked.await_count == int(clears)


def test_broadcast_waits_when_telegram_asks_to(monkeypatch):
    naps = []

    async def sleep(seconds):
        naps.append(seconds)

    monkeypatch.setattr(bc.asyncio, "sleep", sleep)
    monkeypatch.setattr(bc, "AsyncSessionLocal", _Session)
    monkeypatch.setattr(bc, "crud", MagicMock(set_user_blocked=AsyncMock()))
    method = MagicMock()
    bot = MagicMock(copy_message=AsyncMock(side_effect=[
        TelegramRetryAfter(method, "slow down", 7), None,      # user 1: retried
        TelegramForbiddenError(method, "blocked"),             # user 2
        None,                                                  # user 3
    ]))
    result = asyncio.run(bc.broadcast(bot, [1, 2, 3], 10, 20))
    assert (result.sent, result.failed) == (2, 1)
    assert 8 in naps and not bc.is_running()
    assert [c.kwargs["chat_id"] for c in bot.copy_message.await_args_list] == [1, 1, 2, 3]


def test_excel_never_contains_user_formulas():
    from openpyxl import load_workbook

    from handlers.admin_analytics import _build_xlsx
    evil = '=HYPERLINK("http://evil","x")'
    data = {"users": [["full_name"], [evil]], "downloads": [["url"], [evil]]}
    book = load_workbook(io.BytesIO(_build_xlsx(
        [("a", 1)], data, {"summary": "s", "users": "u", "downloads": "d"})))
    for sheet in ("u", "d"):
        assert (book[sheet]["A2"].data_type, book[sheet]["A2"].value) == ("s", evil)


def test_no_undefined_names_in_handlers():
    """The playlist bug was a plain undefined name: compile-time checks miss it."""
    import builtins
    import symtable
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    bad = []
    for folder in ("handlers", "services", "middlewares", "database", "utils", "keyboards"):
        for path in (root / folder).glob("*.py"):
            top = symtable.symtable(path.read_text(encoding="utf-8"), str(path), "exec")
            known = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported()}
            known |= {c.get_name() for c in top.get_children()} | set(dir(builtins))
            known |= {"__file__", "__name__", "__doc__"}
            stack = list(top.get_children())
            while stack:
                table = stack.pop()
                stack += table.get_children()
                bad += [f"{path.name}:{table.get_name()}:{s.get_name()}" for s in table.get_symbols()
                        if s.is_global() and s.is_referenced() and s.get_name() not in known
                        and not s.is_declared_global()]
    assert bad == []
