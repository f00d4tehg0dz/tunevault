"""Plain YouTube: playlists, liked videos, watch later and watch history.

Everything is read with yt-dlp's flat extraction, so a 1,000-video playlist is a
handful of requests. Private feeds (history, liked, watch later, your playlists)
need a signed-in cookies file or `cookies_from_browser`.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlparse

from tunevault.download import open_ydl
from tunevault.models import Collection, Origin, Track
from tunevault.sources.ytmusic import YTMusicSource

FEEDS = {
    "yt:history": (":ythistory", "YouTube - Watch history"),
    "yt:liked": ("https://www.youtube.com/playlist?list=LL", "YouTube - Liked videos"),
    "yt:watchlater": ("https://www.youtube.com/playlist?list=WL", "YouTube - Watch later"),
}

_SPLIT = re.compile(r"\s+[-\u2013\u2014|]\s+")  # hyphen, en dash, em dash or pipe
_NOISE = re.compile(
    r"\s*[\(\[](?:official|lyrics?|audio|video|hd|hq|4k|visuali[sz]er|mv|m/v)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)


class YouTubeSource:
    def __init__(self, ydl_params: dict, ytmusic: YTMusicSource, threads: int = 4):
        self.ydl_params = ydl_params
        self.ytmusic = ytmusic
        self.threads = threads

    def _extract(self, url: str, limit: int | None = None) -> dict:
        params = {
            **self.ydl_params,
            "extract_flat": "in_playlist",
            "skip_download": True,
            "quiet": True,
            "no_warnings": True,
        }
        if limit:
            params["playlistend"] = limit
        with open_ydl(params) as ydl:
            return ydl.extract_info(url, download=False) or {}

    def resolve(self, target: str, history_limit: int, music_only: bool) -> list[Collection]:
        if target == "yt:playlists":
            return self._own_playlists()
        if target in FEEDS:
            url, name = FEEDS[target]
            limit = history_limit if target == "yt:history" else None
            col = self._collection(url, name, limit)
            if target == "yt:history" and music_only:
                col.tracks = self._music_only(col.tracks)
            return [col]
        if target.startswith("yt:"):
            raise ValueError(f"unknown YouTube target {target!r}")

        query = parse_qs(urlparse(target).query)
        if "list" in query and not query["list"][0].startswith("RD"):
            return [self._collection(target, None, None)]
        info = self._extract(target)
        if info.get("_type") == "playlist":
            return [self._to_collection(info, None)]
        track = entry_to_track(info)
        return [Collection(track.display, Origin.YOUTUBE, [track], target)] if track else []

    def _collection(self, url: str, name: str | None, limit: int | None) -> Collection:
        return self._to_collection(self._extract(url, limit), name, url)

    def _to_collection(self, info: dict, name: str | None, url: str | None = None) -> Collection:
        tracks = [t for t in (entry_to_track(e) for e in info.get("entries") or [] if e) if t]
        return Collection(
            name=name or info.get("title") or info.get("id") or "YouTube playlist",
            origin=Origin.YOUTUBE,
            tracks=tracks,
            url=url or info.get("webpage_url"),
        )

    def _own_playlists(self) -> list[Collection]:
        info = self._extract("https://www.youtube.com/feed/playlists")
        out = []
        for entry in info.get("entries") or []:
            pid = (entry or {}).get("id") or ""
            if not pid or pid in ("LL", "WL") or not pid.startswith(("PL", "OLAK", "VL")):
                continue
            pid = pid.removeprefix("VL")
            out.append(self._collection(
                f"https://www.youtube.com/playlist?list={pid}", entry.get("title"), None))
        return out

    def _music_only(self, tracks: list[Track]) -> list[Track]:
        """Keep only videos YouTube Music recognises as songs or music videos."""
        with ThreadPoolExecutor(self.threads * 2) as pool:
            keep = list(pool.map(lambda t: self.ytmusic.is_music(t.video_id), tracks))
        return [t for t, ok in zip(tracks, keep, strict=True) if ok]


def entry_to_track(entry: dict) -> Track | None:
    video_id = entry.get("id")
    title = entry.get("title")
    if not video_id or not title or title in ("[Private video]", "[Deleted video]"):
        return None
    channel = (entry.get("channel") or entry.get("uploader") or "").strip()
    artist, song = split_title(title, channel)
    thumbs = entry.get("thumbnails") or []
    return Track(
        title=song,
        artists=[artist] if artist else [],
        origin=Origin.YOUTUBE,
        source_id=video_id,
        video_id=video_id,
        duration=entry.get("duration"),
        cover_url=thumbs[-1]["url"] if thumbs else None,
        loose_video=not channel.endswith(" - Topic"),
    )


def split_title(title: str, channel: str) -> tuple[str, str]:
    """Best-effort "Artist - Song" split of a video title."""
    clean = _NOISE.sub("", title).strip()
    parts = _SPLIT.split(clean, maxsplit=1)
    if len(parts) == 2 and parts[0] and parts[1]:
        return parts[0].strip(), parts[1].strip(' "')
    artist = re.sub(r"(?i)\s*(- topic|vevo|official)$", "", channel).strip()
    return artist, clean
