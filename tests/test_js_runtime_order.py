"""JS_RUNTIMES order decides which YouTube challenge solver yt-dlp tries first."""
import pytest

from services import downloader

jsc = pytest.importorskip("yt_dlp.extractor.youtube.jsc._builtin.bun")
from yt_dlp.extractor.youtube.jsc._builtin.bun import BunJCP  # noqa: E402
from yt_dlp.extractor.youtube.jsc._builtin.deno import DenoJCP  # noqa: E402
from yt_dlp.extractor.youtube.jsc._builtin.node import NodeJCP  # noqa: E402
from yt_dlp.extractor.youtube.jsc._registry import _jsc_preferences  # noqa: E402


def _score(cls) -> int:
    provider = cls.__new__(cls)  # isinstance() is all the preferences look at
    return sum(pref(provider, []) for pref in _jsc_preferences.value)


def _ranking() -> list[str]:
    classes = [BunJCP, DenoJCP, NodeJCP]
    return [c.PROVIDER_NAME for c in sorted(classes, key=_score, reverse=True)]


def test_listed_order_wins_over_builtin_scores():
    downloader._prefer_js_runtimes_in_order(["bun", "deno", "node"])
    assert _ranking() == ["bun", "deno", "node"]


def test_order_can_change_without_reregistering():
    downloader._prefer_js_runtimes_in_order(["deno", "node", "bun"])
    count = len(_jsc_preferences.value)
    downloader._prefer_js_runtimes_in_order(["node", "bun", "deno"])
    assert len(_jsc_preferences.value) == count
    assert _ranking() == ["node", "bun", "deno"]
