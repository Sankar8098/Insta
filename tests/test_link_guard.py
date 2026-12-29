"""Links are recognised by host name, so nobody can point the server at itself."""

import asyncio

import pytest

from services import downloader as dl
from services.downloader import DownloadError, Downloader, detect_platform, is_url
from utils import link_guard as lg

FAKE = [
    "http://127.0.0.1/clip.mp4?x=tiktok.com",
    "http://169.254.169.254/opc/v1/instance/?x=tiktok.com",
    "http://localhost/pinterest.com",
    "https://evil.example/tiktok.com/a",
    "https://tiktok.com.evil.example/a",
    "https://eviltiktok.com/a",
    "https://tiktok.com@127.0.0.1/a",
    "https://127.0.0.1#@tiktok.com/",
    "https://127.0.0.1\\@tiktok.com/",
    "https://tiktok.com:8080/a",
    "file:///etc/passwd?tiktok.com",
    "http://[::1]/youtube.com",
]

REAL = {
    "https://youtu.be/dQw4w9WgXcQ": "youtube",
    "https://music.youtube.com/watch?v=dQw4w9WgXcQ": "youtube",
    "https://M.YouTube.com/watch?v=dQw4w9WgXcQ": "youtube",
    "www.instagram.com/reel/x/": "instagram",
    "https://instagr.am/p/x/": "instagram",
    "https://vt.tiktok.com/x": "tiktok",
    "https://ru.pinterest.com/pin/1/": "pinterest",
    "https://pin.it/abc": "pinterest",
    "https://www.snapchat.com/spotlight/x": "snapchat",
    "https://l.likee.video/v/x": "likee",
    "x.com/user/status/1": "twitter",
    "https://www.pinterest.com:443/pin/1/": "pinterest",
}


@pytest.mark.parametrize("url", FAKE)
def test_fake_links_are_refused(url):
    assert detect_platform(url) == "other"


@pytest.mark.parametrize("url,platform", REAL.items())
def test_real_links_still_work(url, platform):
    assert detect_platform(url) == platform
    assert is_url(url)


def test_link_inside_text():
    assert is_url("mana https://youtu.be/dQw4w9WgXcQ zo'r")
    assert is_url("mana youtu.be/dQw4w9WgXcQ")
    assert not is_url("Shohruhxon ft. Lola") and not is_url("men@tiktok.com")


@pytest.mark.parametrize("call", ["download", "probe", "list_entries"])
def test_downloader_refuses_even_when_told_the_platform(call, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("the link was opened")

    monkeypatch.setattr(dl.yt_dlp, "YoutubeDL", boom)
    with pytest.raises(DownloadError) as err:
        asyncio.run(getattr(Downloader(), call)(FAKE[0], "tiktok"))
    assert err.value.key == "unsupported_url"


def test_generic_extractor_is_off():
    import yt_dlp

    opts = {**Downloader()._base_opts(), "cachedir": False}
    with yt_dlp.YoutubeDL(opts) as ydl:
        names = {n.lower() for n in ydl._ies}
    assert "generic" not in names
    assert {"youtube", "instagram", "tiktok", "pinterest", "twitter"} <= names


class _Resp:
    def __init__(self, status, location=None):
        self.status, self.headers = status, ({"Location": location} if location else {})

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False


def _session(answers, opened):
    class Session:
        def __init__(self, **_k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *_a): return False

        def get(self, url, **kwargs):
            assert kwargs["allow_redirects"] is False
            opened.append(url)
            return answers[url]
    return Session


def test_short_link_expands_only_inside_the_platform(monkeypatch):
    opened = []
    short, inner = "https://pin.it/a", "https://www.pinterest.com/pin/1/"
    monkeypatch.setattr(lg.aiohttp, "ClientSession", _session(
        {short: _Resp(302, inner), inner: _Resp(200)}, opened))
    assert asyncio.run(lg.expand_short_link(short, "pinterest")) == inner

    opened.clear()
    monkeypatch.setattr(lg.aiohttp, "ClientSession", _session(
        {short: _Resp(302, "http://169.254.169.254/x")}, opened))
    assert asyncio.run(lg.expand_short_link(short, "pinterest")) == short
    assert opened == [short]


def test_snapchat_page_cannot_point_elsewhere(monkeypatch):
    d = Downloader()
    for found, expected in (("http://127.0.0.1/a.mp4", None),
                            ("https://cf-st.sc-cdn.net/a.mp4", "https://cf-st.sc-cdn.net/a.mp4")):
        async def fake(_url, value=found):
            return value
        monkeypatch.setattr(d, "_find_snapchat_unwatermarked", fake)
        assert asyncio.run(d._resolve_snapchat_unwatermarked("https://snapchat.com/x")) == expected
