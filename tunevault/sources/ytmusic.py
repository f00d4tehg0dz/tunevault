"""YouTube Music: library playlists, liked songs, saved songs/albums, history.

Signed-in calls use ytmusicapi "browser" auth, built on the fly from the
youtube.com cookies in the user's cookies.txt (ytmusicapi recomputes the
SAPISIDHASH header from the __Secure-3PAPISID cookie on every request).
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ytmusicapi import YTMusic

from tunevault.cookies import cookies_for, has_youtube_login
from tunevault.models import Collection, Origin, Track

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Video types that are real songs rather than arbitrary uploads.
MUSIC_TYPES = {
    "MUSIC_VIDEO_TYPE_ATV",  # "Art track": official audio from the label
    "MUSIC_VIDEO_TYPE_OMV",  # official music video
    "MUSIC_VIDEO_TYPE_OFFICIAL_SOURCE_MUSIC",
}


class YTMusicSource:
    def __init__(self, cookies_file: Path | None):
        self.cookies_file = cookies_file
        self._anon: YTMusic | None = None
        self._auth: YTMusic | None = None
        self._lock = threading.Lock()
        self.warnings: list[str] = []

    # ----------------------------------------------------------------- clients
    @property
    def anon(self) -> YTMusic:
        with self._lock:
            if self._anon is None:
                self._anon = YTMusic()
            return self._anon

    @property
    def signed_in(self) -> bool:
        return bool(self.cookies_file and has_youtube_login(self.cookies_file))

    @property
    def auth(self) -> YTMusic:
        with self._lock:
            if self._auth is None:
                if not self.signed_in:
                    raise PermissionError(
                        "YouTube Music library and history need a signed-in cookies file "
                        "(set cookies_file to a cookies.txt exported from youtube.com)."
                    )
                headers = {
                    "user-agent": USER_AGENT,
                    "accept": "*/*",
                    "accept-language": "en-US,en;q=0.5",
                    "content-type": "application/json",
                    "x-goog-authuser": "0",
                    "x-origin": "https://music.youtube.com",
                    "origin": "https://music.youtube.com",
                    # Placeholder; ytmusicapi replaces it with a fresh hash per request.
                    "authorization": "SAPISIDHASH 0_0",
                    "cookie": _ytm_cookie(self.cookies_file),
                }
                self._auth = YTMusic(auth=headers)
            return self._auth

    # ---------------------------------------------------------------- resolving
    def resolve(self, target: str, history_limit: int) -> list[Collection]:
        name = target.split(":", 1)[1] if target.startswith("ytm:") else None
        if name == "liked":
            return [self._liked()]
        if name == "playlists":
            return self._library_playlists()
        if name == "songs":
            return [self._library_songs()]
        if name == "albums":
            return self._library_albums()
        if name == "history":
            return [self._history(history_limit)]
        if name is not None:
            raise ValueError(f"unknown YouTube Music target {target!r}")
        return self._from_url(target)

    def _from_url(self, url: str) -> list[Collection]:
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        if "list" in query:
            return [self.playlist(query["list"][0])]
        if parsed.path.startswith("/browse/"):
            browse_id = parsed.path.split("/")[2]
            return [self.album(browse_id)]
        if "v" in query:
            track = self.song(query["v"][0])
            return [Collection(track.display, Origin.YTMUSIC, [track], url)]
        raise ValueError(f"don't know how to read {url}")

    # ------------------------------------------------------------------ fetching
    def _client_for_playlist(self, playlist_id: str) -> YTMusic:
        # Private playlists and the "LM"/"LL" system lists need the signed-in client.
        return self.auth if self.signed_in else self.anon

    def playlist(self, playlist_id: str) -> Collection:
        if playlist_id.startswith("OLAK5uy_"):  # album playlist
            browse_id = self.anon.get_album_browse_id(playlist_id)
            if browse_id:
                return self.album(browse_id)
        data = self._client_for_playlist(playlist_id).get_playlist(playlist_id, limit=None)
        return Collection(
            name=data.get("title") or playlist_id,
            origin=Origin.YTMUSIC,
            tracks=[t for t in (_track(i) for i in data.get("tracks", [])) if t],
            url=f"https://music.youtube.com/playlist?list={playlist_id}",
        )

    def album(self, browse_id: str) -> Collection:
        data = self.anon.get_album(browse_id)
        cover = _thumb(data.get("thumbnails"))
        artists = [a["name"] for a in data.get("artists") or [] if a.get("name")]
        tracks = []
        for item in data.get("tracks", []):
            t = _track(item, album=data.get("title"), cover=cover, fallback_artists=artists)
            if t:
                t.year = data.get("year")
                tracks.append(t)
        return Collection(
            name=f"{', '.join(artists)} - {data.get('title')}",
            origin=Origin.YTMUSIC,
            tracks=tracks,
            url=f"https://music.youtube.com/browse/{browse_id}",
        )

    def song(self, video_id: str) -> Track:
        details = self.anon.get_song(video_id).get("videoDetails", {})
        title, artists = details.get("title", video_id), [details.get("author", "")]
        return Track(
            title=title,
            artists=[a.removesuffix(" - Topic") for a in artists if a],
            origin=Origin.YTMUSIC,
            source_id=video_id,
            video_id=video_id,
            duration=float(details.get("lengthSeconds") or 0) or None,
            cover_url=_thumb((details.get("thumbnail") or {}).get("thumbnails")),
            loose_video=details.get("musicVideoType") not in MUSIC_TYPES,
        )

    def _liked(self) -> Collection:
        data = self.auth.get_liked_songs(limit=None)
        return Collection(
            "YouTube Music - Liked",
            Origin.YTMUSIC,
            [t for t in (_track(i) for i in data.get("tracks", [])) if t],
            "https://music.youtube.com/playlist?list=LM",
        )

    def _library_songs(self) -> Collection:
        items = self.auth.get_library_songs(limit=None)
        return Collection(
            "YouTube Music - Library songs", Origin.YTMUSIC,
            [t for t in (_track(i) for i in items) if t],
        )

    def _library_playlists(self) -> list[Collection]:
        out = []
        for pl in self.auth.get_library_playlists(limit=None):
            pid = pl.get("playlistId")
            # Skip Liked (its own target), Episodes and auto-generated mixes ("RD..."),
            # which are endless radio queues rather than real playlists.
            if not pid or pid in ("LM", "SE") or pid.startswith("RD"):
                continue
            try:
                out.append(self.playlist(pid))
            except Exception as exc:
                self.warnings.append(f"skipped playlist {pl.get('title') or pid}: {exc}")
        return out

    def _library_albums(self) -> list[Collection]:
        return [
            self.album(a["browseId"])
            for a in self.auth.get_library_albums(limit=None)
            if a.get("browseId")
        ]

    def _history(self, limit: int) -> Collection:
        items = self.auth.get_history()[:limit] if limit else self.auth.get_history()
        seen: set[str] = set()
        tracks = []
        for item in items:
            t = _track(item)
            if t and t.source_id not in seen:
                seen.add(t.source_id)
                tracks.append(t)
        return Collection("YouTube Music - History", Origin.YTMUSIC, tracks)

    # ------------------------------------------------------------------ matching
    def search_songs(self, query: str, limit: int = 8) -> list[Track]:
        results = self.anon.search(query, filter="songs", limit=limit)
        return [t for t in (_track(r) for r in results) if t]

    def search_videos(self, query: str, limit: int = 5) -> list[Track]:
        results = self.anon.search(query, filter="videos", limit=limit)
        tracks = [t for t in (_track(r) for r in results) if t]
        for t in tracks:
            t.loose_video = True
        return tracks

    def is_music(self, video_id: str) -> bool:
        try:
            details = self.anon.get_song(video_id).get("videoDetails", {})
        except Exception:
            return False
        return details.get("musicVideoType") in MUSIC_TYPES


def _ytm_cookie(path: Path) -> str:
    jar = cookies_for(path, "youtube.com")
    # ytmusicapi signs requests with __Secure-3PAPISID. Some exports only carry
    # SAPISID, which holds the same value, so fall back to it.
    if "__Secure-3PAPISID" not in jar:
        fallback = jar.get("SAPISID") or jar.get("__Secure-1PAPISID")
        if fallback:
            jar["__Secure-3PAPISID"] = fallback
    return "; ".join(f"{k}={v}" for k, v in jar.items())


def _thumb(thumbnails) -> str | None:
    if not thumbnails:
        return None
    best = max(thumbnails, key=lambda t: t.get("width", 0) * t.get("height", 0))
    # Ask Google's image server for a larger square cover.
    return re.sub(r"=w\d+-h\d+", "=w1200-h1200", best.get("url", "")) or None


def _track(item: dict, album: str | None = None, cover: str | None = None,
           fallback_artists: list[str] | None = None) -> Track | None:
    video_id = item.get("videoId")
    if not video_id or not item.get("title"):
        return None
    artists = [a["name"] for a in item.get("artists") or [] if a.get("name")]
    if not artists:
        artists = list(fallback_artists or [])
    album_name = album or (item.get("album") or {}).get("name")
    return Track(
        title=item["title"],
        artists=[a.removesuffix(" - Topic") for a in artists],
        origin=Origin.YTMUSIC,
        source_id=video_id,
        video_id=video_id,
        album=album_name,
        duration=item.get("duration_seconds"),
        track_number=item.get("trackNumber"),
        explicit=bool(item.get("isExplicit")),
        cover_url=cover or _thumb(item.get("thumbnails")),
        loose_video=item.get("videoType") not in (None, *MUSIC_TYPES),
    )
