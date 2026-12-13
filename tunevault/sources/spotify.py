"""Spotify: tracks, albums, playlists, Liked Songs, saved albums.

Two ways in, picked per request:

* Web player API (via `spotapi`, the library behind spotipyFree). Reads any
  public track/album/playlist with no account. With an `sp_dc` cookie from the
  user's cookies file it also reads Liked Songs, the library and private
  playlists. This is the default because Spotify's official API no longer
  returns the contents of playlists you don't own (Feb 2026 Development Mode
  rules).
* Official Web API (via `spotipy`), only when the user configured their own app
  and ran `tunevault auth spotify`. Used for library targets when available.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any, TypeVar

from tunevault.cookies import cookies_for, has_spotify_login
from tunevault.models import Collection, Origin, Track

T = TypeVar("T")

_URL = re.compile(
    r"(?:open\.spotify\.com/(?:intl-\w+/)?|spotify:)(track|album|playlist|artist)[/:]([A-Za-z0-9]{22})"
)
LIBRARY_TARGETS = ("spotify:liked", "spotify:playlists", "spotify:albums")
_TIMEOUT = 90  # seconds per web-player request; Spotify sometimes never answers


class SpotifyError(RuntimeError):
    pass


def _with_timeout(fn: Callable[[], T], what: str) -> T:
    pool = ThreadPoolExecutor(1)
    try:
        return pool.submit(fn).result(timeout=_TIMEOUT)
    except FutureTimeout:
        raise SpotifyError(
            f"Spotify did not answer while reading {what}. Spotify-made playlists "
            "(IDs starting 37i9dQZF) are often blocked for third-party tools; "
            "copy the songs into a playlist of your own and use that."
        ) from None
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


class SpotifySource:
    def __init__(self, cookies_file: Path | None, api_client: Any | None = None):
        self.cookies_file = cookies_file
        self.api = api_client  # spotipy.Spotify or None
        self._login = None
        self._lock = threading.Lock()
        import spotapi
        import SpotipyFree  # noqa: F401  (patches spotapi's token secret on import)

        self._spotapi = spotapi

    # ------------------------------------------------------------------ helpers
    @property
    def can_login(self) -> bool:
        return bool(self.cookies_file and has_spotify_login(self.cookies_file))

    def _web_login(self):
        with self._lock:
            if self._login is None:
                if not self.can_login:
                    raise PermissionError(
                        "Spotify Liked Songs and your library need either an sp_dc cookie "
                        "in your cookies file (export cookies while signed in to "
                        "open.spotify.com) or the official API (`tunevault auth spotify`)."
                    )
                sa = self._spotapi
                cfg = sa.Config(logger=sa.NoopLogger())
                dump = {"identifier": "tunevault",
                        "cookies": cookies_for(self.cookies_file, "spotify.com")}
                self._login = sa.Login.from_cookies(dump, cfg)
            return self._login

    def _client(self):
        """TLS client to use for 'public' calls; signed-in if we can, so private
        playlists resolve too."""
        if self.can_login:
            return self._web_login().client
        return self._spotapi.TLSClient("chrome120", "", auto_retries=3)

    # ---------------------------------------------------------------- resolving
    def resolve(self, target: str) -> list[Collection]:
        if target == "spotify:liked":
            return [self.liked()]
        if target == "spotify:playlists":
            return self.library_playlists()
        if target == "spotify:albums":
            return self.library_albums()
        m = _URL.search(target)
        if not m:
            raise ValueError(f"not a Spotify link: {target}")
        kind, sid = m.groups()
        if kind == "track":
            t = self.track(sid)
            return [Collection(t.display, Origin.SPOTIFY, [t], target)]
        if kind == "album":
            return [self.album(sid)]
        if kind == "playlist":
            return [self.playlist(sid)]
        return self.artist(sid)

    # -------------------------------------------------------------- web player
    def track(self, track_id: str) -> Track:
        sa = self._spotapi
        data = _with_timeout(
            lambda: sa.Song(client=self._client()).get_track_info(track_id),
            f"track {track_id}")["data"]["trackUnion"]
        artists = [a for a in (data.get("firstArtist") or {}).get("items", [])]
        artists += [a for a in (data.get("otherArtists") or {}).get("items", [])]
        return _web_track(data, track_id, artists=artists)

    def playlist(self, playlist_id: str) -> Collection:
        sa = self._spotapi

        def fetch():
            pl = sa.PublicPlaylist(playlist_id, client=self._client())
            head = pl.get_playlist_info(limit=1)["data"]["playlistV2"]
            if "content" not in head:
                raise SpotifyError(
                    f"playlist {playlist_id} is private or unavailable; add an sp_dc "
                    "cookie to read your private playlists")
            items = []
            for chunk in pl.paginate_playlist():
                items.extend(chunk.get("items", []))
            return head, items

        head, items = _with_timeout(fetch, f"playlist {playlist_id}")
        tracks = []
        for item in items:
            node = (item.get("itemV2") or {}).get("data") or {}
            if node.get("__typename") != "Track":
                continue  # episodes, local files, unavailable
            tracks.append(_web_track(node, _id(node.get("uri"))))
        return Collection(
            name=head.get("name") or playlist_id,
            origin=Origin.SPOTIFY,
            tracks=tracks,
            url=f"https://open.spotify.com/playlist/{playlist_id}",
        )

    def album(self, album_id: str) -> Collection:
        sa = self._spotapi

        def fetch():
            client = sa.PublicAlbum(album_id, client=self._client())
            info = client.get_album_info()["data"]["albumUnion"]
            items = []
            for chunk in client.paginate_album():
                items.extend(chunk)
            return info, items

        info, items = _with_timeout(fetch, f"album {album_id}")
        album_artists = [_artist_name(a) for a in (info.get("artists") or {}).get("items", [])]
        cover = _best_image((info.get("coverArt") or {}).get("sources"))
        year = ((info.get("date") or {}).get("isoString") or "")[:4] or None
        tracks = []
        for item in items:
            node = item.get("track") or {}
            t = _web_track(node, _id(node.get("uri")))
            t.album, t.cover_url, t.year = info.get("name"), cover, year
            if not t.artists:
                t.artists = album_artists
            tracks.append(t)
        return Collection(
            name=f"{', '.join(album_artists)} - {info.get('name')}",
            origin=Origin.SPOTIFY,
            tracks=tracks,
            url=f"https://open.spotify.com/album/{album_id}",
        )

    def artist(self, artist_id: str) -> list[Collection]:
        sa = self._spotapi
        data = _with_timeout(lambda: sa.Artist(client=self._client()).get_artist(artist_id),
                             f"artist {artist_id}")["data"]["artistUnion"]
        out = []
        for group in ("albums", "singles"):
            for release in ((data.get("discography") or {}).get(group) or {}).get("items", []):
                for rel in (release.get("releases") or {}).get("items", []):
                    if rel.get("id"):
                        out.append(self.album(rel["id"]))
        return out

    def liked(self) -> Collection:
        if self.api is not None:
            return self._api_liked()
        sa = self._spotapi

        def fetch():
            pp = sa.PrivatePlaylist(self._web_login())
            items = []
            for chunk in pp.paginate_saved_tracks():
                items.extend(chunk.get("items", []))
            return items

        tracks = []
        for raw in _with_timeout(fetch, "Liked Songs"):
            node = (raw.get("track") or {}).get("data") or {}
            uri = (raw.get("track") or {}).get("_uri")
            if node:
                tracks.append(_web_track(node, _id(uri)))
        return Collection("Spotify - Liked Songs", Origin.SPOTIFY, tracks,
                          "https://open.spotify.com/collection/tracks")

    def _library_items(self) -> Iterator[tuple[str, str, dict]]:
        sa = self._spotapi
        lib = _with_timeout(lambda: sa.PrivatePlaylist(self._web_login()).get_library(1000),
                            "your library")
        for entry in lib["data"]["me"]["libraryV3"]["items"]:
            item = entry.get("item") or {}
            data = item.get("data") or {}
            yield data.get("__typename", ""), _id(item.get("_uri")), data

    def library_playlists(self) -> list[Collection]:
        if self.api is not None:
            return self._api_playlists()
        return [self.playlist(pid) for kind, pid, _ in self._library_items()
                if kind == "Playlist" and pid]

    def library_albums(self) -> list[Collection]:
        if self.api is not None:
            return self._api_albums()
        return [self.album(aid) for kind, aid, _ in self._library_items()
                if kind == "Album" and aid]

    # ------------------------------------------------------------ official API
    def _api_pages(self, first: dict) -> Iterator[dict]:
        page = first
        while page:
            yield from page.get("items", [])
            page = self.api.next(page) if page.get("next") else None

    def _api_liked(self) -> Collection:
        tracks = [_api_track(i["track"]) for i in self._api_pages(self.api._get("me/tracks", limit=50))
                  if i.get("track") and i["track"].get("id")]
        return Collection("Spotify - Liked Songs", Origin.SPOTIFY, tracks,
                          "https://open.spotify.com/collection/tracks")

    def _api_playlists(self) -> list[Collection]:
        me = self.api.current_user()["id"]
        out = []
        for pl in self._api_pages(self.api._get("me/playlists", limit=50)):
            if (pl.get("owner") or {}).get("id") == me:
                items = self._api_pages(self.api._get(f"playlists/{pl['id']}/items", limit=100))
                tracks = []
                for it in items:
                    obj = it.get("item") or it.get("track") or {}
                    if obj.get("type") == "track" and obj.get("id"):
                        tracks.append(_api_track(obj))
                out.append(Collection(pl["name"], Origin.SPOTIFY, tracks,
                                      f"https://open.spotify.com/playlist/{pl['id']}"))
            else:
                # Development Mode apps get metadata only for playlists you follow.
                try:
                    out.append(self.playlist(pl["id"]))
                except SpotifyError:
                    continue
        return out

    def _api_albums(self) -> list[Collection]:
        out = []
        for it in self._api_pages(self.api._get("me/albums", limit=50)):
            al = it["album"]
            tracks = []
            for tr in self._api_pages(self.api._get(f"albums/{al['id']}/tracks", limit=50)):
                tr["album"] = al
                tracks.append(_api_track(tr))
            artist = ", ".join(a["name"] for a in al.get("artists", []))
            out.append(Collection(f"{artist} - {al['name']}", Origin.SPOTIFY, tracks,
                                  f"https://open.spotify.com/album/{al['id']}"))
        return out


# --------------------------------------------------------------------- parsing
def _id(uri: str | None) -> str:
    return (uri or "").rsplit(":", 1)[-1]


def _artist_name(a: dict) -> str:
    return ((a.get("profile") or {}).get("name") or a.get("name") or "").strip()


def _best_image(sources: list | None) -> str | None:
    if not sources:
        return None
    return max(sources, key=lambda s: (s.get("width") or 0))["url"]


def _web_track(node: dict, track_id: str, artists: list | None = None) -> Track:
    if artists is None:
        artists = (node.get("artists") or {}).get("items", [])
    album = node.get("albumOfTrack") or {}
    dur = (node.get("trackDuration") or node.get("duration") or {}).get("totalMilliseconds")
    return Track(
        title=node.get("name", ""),
        artists=[n for n in (_artist_name(a) for a in artists) if n],
        origin=Origin.SPOTIFY,
        source_id=track_id,
        album=album.get("name"),
        duration=dur / 1000 if dur else None,
        track_number=node.get("trackNumber"),
        disc_number=node.get("discNumber"),
        year=(((album.get("date") or {}).get("isoString")) or "")[:4] or None,
        cover_url=_best_image((album.get("coverArt") or {}).get("sources")),
        explicit=(node.get("contentRating") or {}).get("label") == "EXPLICIT",
    )


def _api_track(tr: dict) -> Track:
    album = tr.get("album") or {}
    images = album.get("images") or []
    return Track(
        title=tr.get("name", ""),
        artists=[a["name"] for a in tr.get("artists", []) if a.get("name")],
        origin=Origin.SPOTIFY,
        source_id=tr["id"],
        album=album.get("name"),
        duration=(tr.get("duration_ms") or 0) / 1000 or None,
        isrc=(tr.get("external_ids") or {}).get("isrc"),
        track_number=tr.get("track_number"),
        disc_number=tr.get("disc_number"),
        year=(album.get("release_date") or "")[:4] or None,
        cover_url=images[0]["url"] if images else None,
        explicit=bool(tr.get("explicit")),
    )


def make_api_client(client_id: str, client_secret: str | None, redirect_uri: str,
                    cache_path: Path, interactive: bool = False):
    """Official API client using the user's own app, or None if not signed in yet."""
    import spotipy
    from spotipy.cache_handler import CacheFileHandler
    from spotipy.oauth2 import SpotifyOAuth, SpotifyPKCE

    scope = "user-library-read playlist-read-private playlist-read-collaborative"
    cache = CacheFileHandler(cache_path=str(cache_path))
    if client_secret:
        auth = SpotifyOAuth(client_id=client_id, client_secret=client_secret,
                            redirect_uri=redirect_uri, scope=scope, cache_handler=cache,
                            open_browser=True)
    else:
        auth = SpotifyPKCE(client_id=client_id, redirect_uri=redirect_uri, scope=scope,
                           cache_handler=cache, open_browser=True)
    if not interactive and not cache.get_cached_token():
        return None
    client = spotipy.Spotify(auth_manager=auth, requests_timeout=30, retries=3)
    client.current_user()  # triggers the browser sign-in when interactive
    return client
