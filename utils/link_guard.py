"""
utils/link_guard.py — decide which links the bot may open.

Users send arbitrary text, and the server opens the links in it. Platforms
are therefore recognised by the parsed HOST NAME only: a substring check
would accept http://127.0.0.1/x?tiktok.com and let anyone make the server
request internal addresses (SSRF).
"""

from __future__ import annotations

import re
from typing import Iterable, Optional
from urllib.parse import urljoin, urlsplit

import aiohttp

# Registrable domains of every supported platform; sub-domains are included.
PLATFORM_DOMAINS: dict[str, tuple[str, ...]] = {
    "instagram": ("instagram.com", "instagr.am"),
    "tiktok": ("tiktok.com",),
    "youtube": ("youtube.com", "youtu.be"),
    "snapchat": ("snapchat.com", "snap.app"),
    "likee": ("likee.video", "likee.com"),
    "pinterest": ("pinterest.com", "pin.it", "pinterest.com.au", "pinterest.com.mx"),
    "twitter": ("x.com", "twitter.com"),
    # Threads is NOT listed: yt-dlp has no Threads extractor ("Unsupported
    # URL", checked 2026-12-29), so its links get platform_not_supported
    # right away instead of a slow failure.
}

# Snapchat's media CDN (direct links found inside its pages).
SNAPCHAT_CDN: tuple[str, ...] = ("sc-cdn.net", "snapchat.com")

_SCHEME = re.compile(r"^[a-z][a-z0-9+.\-]*://", re.I)
_LINK_IN_TEXT = re.compile(
    r"(?<![\w@./-])(?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?:[/?#]\S*)?", re.I
)
_MAX_REDIRECTS = 5
_REDIRECT_CODES = {301, 302, 303, 307, 308}


def link_host(url: str) -> Optional[str]:
    """
    Lower-case host of an http(s) link ("https://" may be missing), or None
    when it is not a plain web link: other schemes, user:password@ parts,
    non-standard ports and malformed URLs are all refused.
    """
    url = (url or "").strip()
    # Characters that different URL parsers read differently.
    if not url or any(c.isspace() or c == "\\" or ord(c) < 32 for c in url):
        return None
    if not _SCHEME.match(url):
        url = "https://" + url
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or "@" in parts.netloc:
        return None
    if port not in (None, 80, 443) or not parts.hostname:
        return None
    return parts.hostname.lower().rstrip(".")


def host_in(host: Optional[str], domains: Iterable[str]) -> bool:
    """True when `host` is one of `domains` or a sub-domain of one."""
    return bool(host) and any(host == d or host.endswith("." + d) for d in domains)


def platform_of(url: str) -> str:
    """Platform name for a single link, "other" when it is not supported."""
    host = link_host(url)
    for platform, domains in PLATFORM_DOMAINS.items():
        if host_in(host, domains):
            return platform
    return "other"


def links_in(text: str) -> list[str]:
    """Things that look like links inside free text."""
    return [m.group(0) for m in _LINK_IN_TEXT.finditer(text or "")]


def is_allowed(url: str, platform: str) -> bool:
    """May the server open `url` as a link of `platform`?"""
    return host_in(link_host(url), PLATFORM_DOMAINS.get(platform, ()))


def needs_expanding(url: str) -> bool:
    """Short links that no site-specific yt-dlp extractor reads directly."""
    host = link_host(url)
    path = url.split("?", 1)[0]
    return (
        host_in(host, ("pin.it", "instagr.am", "snap.app", "l.likee.video", "m.tiktok.com"))
        or (host_in(host, ("instagram.com",)) and "/share/" in path)
        or (host_in(host, ("snapchat.com",)) and "/t/" in path)
    )


async def expand_short_link(url: str, platform: str, timeout: float = 10.0) -> str:
    """
    Follow a short link (pin.it/..., instagram.com/share/...) by hand.

    Every hop must stay on the platform's own domains, so a redirect can
    never lead the server to another host. Returns the last allowed URL.
    """
    current = url
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
        for _hop in range(_MAX_REDIRECTS):
            async with session.get(
                current, allow_redirects=False, headers={"User-Agent": "Mozilla/5.0"}
            ) as resp:
                location = resp.headers.get("Location")
                if resp.status not in _REDIRECT_CODES or not location:
                    break
            target = urljoin(current, location)
            if not is_allowed(target, platform):
                break
            current = target
    return current


__all__ = [
    "PLATFORM_DOMAINS", "SNAPCHAT_CDN", "link_host", "host_in", "platform_of",
    "links_in", "is_allowed", "needs_expanding", "expand_short_link",
]
