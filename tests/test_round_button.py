"""The "round video" button under a downloaded video."""

import asyncio
import shutil
import subprocess
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import pytest

import handlers.download as hd
import handlers.menu_commands as mc

MB = 1024 * 1024


def tr(key, **_kw):
    return key


def _press(monkeypatch, size, duration=30, ref=None):
    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *_a): return False

    start = AsyncMock()
    monkeypatch.setattr(mc, "start_round", start)
    monkeypatch.setattr(hd, "AsyncSessionLocal", Session)
    monkeypatch.setattr(hd, "crud", MagicMock(get_link_ref=AsyncMock(return_value=ref)))
    video = NS(file_id="F", file_size=size, duration=duration)
    callback = NS(data="rv:4", from_user=NS(id=5), answer=AsyncMock(),
                  message=NS(video=video, document=None))
    asyncio.run(hd.handle_round_video(callback, tr))
    return start, callback.answer


def test_button_is_under_videos():
    data = [b.callback_data for row in hd._video_keyboard(tr, 4).inline_keyboard for b in row]
    assert data == ["sw:a:4", "rc:4", "rv:4", None]


def test_small_video_comes_from_telegram_for_the_person_who_pressed(monkeypatch):
    start, answer = _press(monkeypatch, 1 * MB)
    assert start.await_args.kwargs == {"user_id": 5, "fetch": None}
    answer.assert_awaited_once_with("round_converting")


def test_long_video_is_announced(monkeypatch):
    _start, answer = _press(monkeypatch, 1 * MB, duration=200)
    answer.assert_awaited_once_with("round_first_minute")


def test_big_video_is_fetched_from_its_link(monkeypatch):
    start, _answer = _press(monkeypatch, 30 * MB, ref=NS(url="u", platform="youtube"))
    assert start.await_args.kwargs["fetch"] is not None
    start, answer = _press(monkeypatch, 30 * MB, ref=None)
    start.assert_not_awaited()
    assert answer.await_args.args == ("round_too_big",)


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")
def test_real_conversion_is_square_and_at_most_a_minute(tmp_path):
    src = tmp_path / "in.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x284:r=5:d=65",
                    "-f", "lavfi", "-i", "sine=d=65", "-shortest", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", str(src)], check=True, stdin=subprocess.DEVNULL)
    seen = {}

    async def note(video_note):
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                              "stream=width,height:format=duration", "-of", "csv=p=0", str(video_note.path)],
                             capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.split()
        seen["size"], seen["seconds"] = out[0].strip(","), float(out[1])

    message = MagicMock(answer=AsyncMock(), answer_video_note=note)

    async def fetch():
        return src
    asyncio.run(mc._convert_to_round(message, "F", 5, tr, fetch))
    assert seen["size"] == "384,384" and 59 <= seen["seconds"] <= 60.5
    assert not src.exists()
