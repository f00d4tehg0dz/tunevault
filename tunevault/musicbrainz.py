"""MusicBrainz lookups for clean, consistent tags, plus Cover Art Archive covers.

MusicBrainz asks clients to send a descriptive User-Agent and make at most one
request per second, so every call goes through one throttled session.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field

import requests
from rapidfuzz import fuzz

from tunevault import __version__
from tunevault.matching import base_title
from tunevault.models import Origin, Track, normalize

API = "https://musicbrainz.org/ws/2"
CAA = "https://coverartarchive.org"
ACCEPT = 75.0

# Words in a recording's disambiguation or title that mean "not the studio version".
_ALT = ("live", "demo", "remix", "acoustic", "instrumental", "karaoke", "edit", "mix",
        "version", "session", "rehearsal", "remaster")
_BAD_SECONDARY = {"Live", "Compilation", "Remix", "DJ-mix", "Mixtape/Street", "Demo", "Karaoke"}


@dataclass
class MBMatch:
    score: float
    recording_id: str
    title: str
    artists: list[str]
    artist_ids: list[str]
    artist_credit: str
    release_id: str | None = None
    release_group_id: str | None = None
    album: str | None = None
    album_artist: str | None = None
    date: str | None = None
    track_number: int | None = None
    track_total: int | None = None
    disc_number: int | None = None
    disc_total: int | None = None
    tags: list[str] = field(default_factory=list)

    @property
    def year(self) -> str | None:
        return self.date[:4] if self.date else None



def _quote(text: str) -> str:
    return '"' + re.sub(r'([\\"])', r"\\\1", text) + '"'


def _credit(credits: list[dict]) -> tuple[list[str], list[str], str]:
    names = [c.get("name") or (c.get("artist") or {}).get("name", "") for c in credits]
    ids = [(c.get("artist") or {}).get("id", "") for c in credits]
    joined = "".join((c.get("name") or "") + (c.get("joinphrase") or "") for c in credits)
    return [n for n in names if n], [i for i in ids if i], joined.strip()


class MusicBrainz:
    def __init__(self, contact: str | None = None):
        agent = f"tunevault/{__version__}"
        agent += f" ( {contact} )" if contact else " ( local music tagger )"
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": agent, "Accept": "application/json"})
        self._lock = threading.Lock()
        self._last = 0.0
        self._cache: dict[str, MBMatch | None] = {}

    def _get(self, path: str, params: dict) -> dict:
        for attempt in range(4):
            with self._lock:  # one request per second across all threads
                wait = self._last + 1.05 - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                self._last = time.monotonic()
                r = self.session.get(f"{API}/{path}", params={**params, "fmt": "json"}, timeout=30)
            if r.status_code == 503:  # rate limited: back off and retry
                time.sleep(2 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError("MusicBrainz kept refusing requests (rate limited)")

    # ------------------------------------------------------------------ lookup
    def lookup(self, track: Track) -> MBMatch | None:
        artist = track.artists[0] if track.artists else ""
        key = "|".join([track.isrc or "", normalize(artist), normalize(track.title),
                        normalize(track.album or ""), str(round(track.duration or 0))])
        if key in self._cache:
            return self._cache[key]
        best = None
        title = base_title(track.title) or track.title
        base = f"recording:{_quote(title)}"
        if artist:
            base += f" AND artist:{_quote(artist)}"
        studio = (" AND status:official AND NOT video:true"
                  + "".join(f" AND NOT secondarytype:{t}" for t in ("live", "compilation", "dj-mix", "remix", "demo")))
        queries = []
        if track.isrc:
            queries.append(f"isrc:{track.isrc}")
        if track.album:
            queries.append(f"{base} AND release:{_quote(track.album)}")
        if track.duration:
            ms = int(track.duration * 1000)
            queries.append(f"{base}{studio} AND dur:[{ms - 6000} TO {ms + 6000}]")
        queries.append(base + studio if not track.duration else base)
        for query in queries:
            try:
                data = self._get("recording/", {"query": query, "limit": 25})
            except (requests.RequestException, RuntimeError):
                continue
            for rec in data.get("recordings", []):
                m = self._score(track, rec)
                if m and (best is None or m.score > best.score):
                    best = m
            if best and best.score >= ACCEPT + 15:
                break
        result = best if best and best.score >= ACCEPT else None
        if result:
            result.score = min(100.0, result.score)
        self._cache[key] = result
        return result

    def _score(self, want: Track, rec: dict) -> MBMatch | None:
        artists, artist_ids, credit = _credit(rec.get("artist-credit") or [])
        title = rec.get("title") or ""
        t = max(fuzz.token_set_ratio(normalize(want.title), normalize(title)),
                fuzz.token_set_ratio(normalize(base_title(want.title)), normalize(base_title(title))))
        if want.artists and artists:
            a = max(fuzz.token_set_ratio(normalize(x), normalize(credit)) for x in want.artists)
        else:
            a = 50.0
        s = 0.6 * t + 0.4 * a
        length = rec.get("length")
        if want.duration and length:
            diff = abs(want.duration - length / 1000)
            s += 5 if diff <= 3 else -10 if diff > 10 else 0
            if diff > 30:
                s -= 30
        alt = f"{rec.get('disambiguation') or ''} {title}".lower()
        wanted = want.title.lower()
        for word in _ALT:
            if word in alt and word not in wanted:
                s -= 8
        if rec.get("video"):
            s -= 10

        release, rel_score = self._pick_release(want, rec.get("releases") or [])
        s += rel_score
        m = MBMatch(
            score=s,
            recording_id=rec["id"], title=title, artists=artists,
            artist_ids=artist_ids, artist_credit=credit,
            date=rec.get("first-release-date"),
            tags=[x["name"] for x in sorted(rec.get("tags") or [], key=lambda x: -x.get("count", 0))],
        )
        if release:
            rg = release.get("release-group") or {}
            ra, _, rcredit = _credit(release.get("artist-credit") or rec.get("artist-credit") or [])
            medium = (release.get("media") or [{}])[0]
            trk = (medium.get("track") or [{}])[0]
            m.release_id = release.get("id")
            m.release_group_id = rg.get("id")
            m.album = release.get("title")
            m.album_artist = rcredit or (ra[0] if ra else None)
            dates = [d for d in (release.get("date"), m.date) if d]
            m.date = min(dates) if dates else None
            m.track_number = _int(trk.get("number"))
            m.track_total = medium.get("track-count")
            m.disc_number = medium.get("position")
        return m

    @staticmethod
    def _pick_release(want: Track, releases: list[dict]) -> tuple[dict | None, float]:
        """Prefer the official studio album the song first came out on; match the
        album name from the source when there is one."""
        best, best_s = None, -1e9
        artist = normalize(want.artists[0]) if want.artists else ""
        for rel in releases:
            rg = rel.get("release-group") or {}
            s = 0.0
            if rel.get("status") == "Official":
                s += 6
            elif rel.get("status") in ("Bootleg", "Promotion", "Pseudo-Release"):
                s -= 12
            s += {"Album": 5, "EP": 3, "Single": 2}.get(rg.get("primary-type") or "", 0)
            if set(rg.get("secondary-types") or []) & _BAD_SECONDARY:
                s -= 10
            _, _, rcredit = _credit(rel.get("artist-credit") or [])
            if rcredit:
                if normalize(rcredit) == "various artists":
                    s -= 8
                elif artist and fuzz.token_set_ratio(artist, normalize(rcredit)) >= 90:
                    s += 4
            title_l = (rel.get("title") or "").lower()
            for word in ("live", "best of", "greatest hits", "hits", "collection", "anthology", "essential"):
                if re.search(rf"\b{word}\b", title_l) and word not in (want.album or "").lower():
                    s -= 6
            if want.album:
                # Plain ratio, so "Global Warming" prefers "Global Warming" over the
                # "Global Warming: Meltdown" deluxe edition.
                s += (fuzz.ratio(normalize(want.album), normalize(rel.get("title") or "")) - 60) / 4
            year = (rel.get("date") or "")[:4]
            if year.isdigit():
                s += max(0.0, (2030 - int(year)) / 15)  # older releases are usually the original
            if s > best_s:
                best, best_s = rel, s
        if best is None:
            return None, -5.0
        return best, best_s / 2

    @staticmethod
    def cover_urls(release_id: str | None, release_group_id: str | None = None) -> list[str]:
        urls = []
        if release_id:
            urls.append(f"{CAA}/release/{release_id}/front-1200")
        if release_group_id:
            urls.append(f"{CAA}/release-group/{release_group_id}/front-1200")
        return urls


def apply(track: Track, m: MBMatch, override: bool) -> None:
    """Copy MusicBrainz data onto a track.

    With override (sources with messy metadata, like YouTube uploads, or the
    organize command) MusicBrainz wins. Otherwise only empty fields are filled,
    so Spotify's own titles and artist spelling stay as they are.
    """
    same_album = (not track.album or not m.album
                  or fuzz.token_set_ratio(normalize(track.album), normalize(m.album)) >= 85)

    def put(attr: str, value) -> None:
        if value in (None, "", []):
            return
        if override or getattr(track, attr) in (None, "", []):
            setattr(track, attr, value)

    put("title", m.title)
    put("artists", m.artists)
    put("year", m.year)
    put("genre", m.tags[0].title() if m.tags else None)
    track.mb_recording_id = m.recording_id
    track.mb_artist_ids = m.artist_ids
    # Album details only make sense together, and only when it is the same album
    # the source has (or override is on and MusicBrainz decides the album).
    if override or same_album:
        put("album", m.album)
        put("album_artist", m.album_artist)
        put("track_number", m.track_number)
        put("track_total", m.track_total)
        put("disc_number", m.disc_number)
        track.mb_release_id = m.release_id
        track.mb_release_group_id = m.release_group_id


def should_override(track: Track) -> bool:
    return track.origin != Origin.SPOTIFY


def _int(value) -> int | None:
    try:
        return int(str(value).split("/")[0])
    except (TypeError, ValueError):
        return None
