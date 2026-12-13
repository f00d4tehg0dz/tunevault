"""Source-independent data model."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum


class Origin(StrEnum):
    SPOTIFY = "spotify"
    YOUTUBE = "youtube"
    YTMUSIC = "ytmusic"
    TAKEOUT = "takeout"
    LOCAL = "local"  # a file already on disk (the organize command)


@dataclass
class Track:
    """One song, as described by the service it came from.

    `video_id` is set when the source already points at a playable YouTube video
    (YouTube / YouTube Music items). Spotify tracks start without one and get it
    from the matcher.
    """

    title: str
    artists: list[str]
    origin: Origin
    source_id: str
    album: str | None = None
    duration: float | None = None  # seconds
    isrc: str | None = None
    track_number: int | None = None
    disc_number: int | None = None
    year: str | None = None
    cover_url: str | None = None
    explicit: bool = False
    video_id: str | None = None
    album_artist: str | None = None
    track_total: int | None = None
    disc_total: int | None = None
    genre: str | None = None
    # MusicBrainz IDs, filled when the MusicBrainz lookup is on.
    mb_recording_id: str | None = None
    mb_release_id: str | None = None
    mb_release_group_id: str | None = None
    mb_artist_ids: list[str] = field(default_factory=list)
    # True when video_id points at an arbitrary upload (watch history, YouTube
    # playlists) rather than a YouTube Music song; the matcher may swap it for
    # a cleaner YouTube Music audio track.
    loose_video: bool = False

    @property
    def artist(self) -> str:
        return ", ".join(self.artists) if self.artists else "Unknown Artist"

    @property
    def display(self) -> str:
        return f"{self.artist} - {self.title}"

    @property
    def key(self) -> str:
        """Stable identity used by the download archive."""
        return f"{self.origin.value}:{self.source_id}"

    @property
    def fuzzy_key(self) -> str:
        """Loose identity used to spot the same song coming from two services."""
        return normalize(f"{self.artists[0] if self.artists else ''} {self.title}")


@dataclass
class Collection:
    """A named list of tracks: a playlist, album, liked songs, history..."""

    name: str
    origin: Origin
    tracks: list[Track] = field(default_factory=list)
    url: str | None = None
    # Only some of the playlist's songs (a retry run): add to its .m3u8, don't replace it.
    partial: bool = False


_PAREN = re.compile(r"[\(\[](?:official|lyrics?|audio|video|hd|hq|4k|visuali[sz]er|mv)[^\)\]]*[\)\]]",
                    re.IGNORECASE)


def normalize(text: str) -> str:
    """Lower-case, strip accents, noise words and punctuation for fuzzy comparison."""
    text = _PAREN.sub(" ", text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace("&", " and ")
    text = re.sub(r"\b(feat|ft|featuring|with)\b\.?", " ", text)
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()
