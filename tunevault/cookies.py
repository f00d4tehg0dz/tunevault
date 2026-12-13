"""Read a Netscape cookies.txt and hand the relevant cookies to each client.

Only cookies for the domain a client talks to are ever passed on. Cookie values
are never logged.
"""

from __future__ import annotations

from functools import lru_cache
from http.cookiejar import MozillaCookieJar
from pathlib import Path


class CookieError(RuntimeError):
    pass


@lru_cache(maxsize=4)
def load_jar(path: Path) -> MozillaCookieJar:
    if not path.is_file():
        raise CookieError(f"cookies file not found: {path}")
    jar = MozillaCookieJar(str(path))
    try:
        jar.load(ignore_discard=True, ignore_expires=True)
    except Exception as exc:  # LoadError / OSError
        raise CookieError(
            f"{path} is not a Netscape cookies.txt file ({exc}). Export it with a "
            "'Get cookies.txt' style browser extension."
        ) from exc
    return jar


def cookies_for(path: Path, domain: str) -> dict[str, str]:
    """All cookies whose domain is `domain` or one of its sub-domains."""
    domain = domain.lstrip(".")
    out: dict[str, str] = {}
    for c in load_jar(path):
        d = c.domain.lstrip(".")
        if (d == domain or d.endswith("." + domain)) and c.value is not None:
            out[c.name] = c.value
    return out


def cookie_header(path: Path, domain: str) -> str:
    return "; ".join(f"{k}={v}" for k, v in cookies_for(path, domain).items())


def has_youtube_login(path: Path) -> bool:
    names = cookies_for(path, "youtube.com")
    return "__Secure-3PAPISID" in names or "SAPISID" in names


def has_spotify_login(path: Path) -> bool:
    return "sp_dc" in cookies_for(path, "spotify.com")


def domains(path: Path) -> list[str]:
    """Distinct domains present in the file (for the `doctor` command)."""
    return sorted({c.domain.lstrip(".") for c in load_jar(path)})
