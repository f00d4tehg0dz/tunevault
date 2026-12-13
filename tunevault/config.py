"""Settings, loaded from a TOML file and overridden by command-line flags.

Lookup order for the file: --config PATH, ./tunevault.toml, then the per-user
config dir (e.g. %APPDATA%\\tunevault\\config.toml on Windows).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from platformdirs import user_config_dir, user_data_dir

APP = "tunevault"
CONFIG_DIR = Path(user_config_dir(APP, appauthor=False))
DATA_DIR = Path(user_data_dir(APP, appauthor=False))

AUDIO_FORMATS = ("mp3", "m4a", "opus", "flac")


def _default_output_dir() -> Path:
    # TUNEVAULT_OUTPUT_DIR lets the Docker image default to its /music volume.
    env = os.environ.get("TUNEVAULT_OUTPUT_DIR")
    return Path(env).expanduser() if env else Path.home() / "Music" / "tunevault"


@dataclass
class Settings:
    # Where files go and how they are named.
    output_dir: Path = field(default_factory=lambda: _default_output_dir())
    # A template or a preset: flat, artist-album, artist-year-album, plex.
    # "/" makes folders, e.g. "{album_artist}/{album}/{track} {title}".
    filename: str = "{artist} - {title}"
    # Put each playlist in its own sub-folder instead of one flat folder.
    playlist_folders: bool = False
    write_m3u: bool = True

    # Audio.
    format: str = "mp3"
    bitrate: str = "192k"  # ignored for flac / when keeping the original stream

    # Cover art: embed it in each file, and/or save it next to the music
    # (cover.jpg in album folders, "Song.jpg" in a flat folder).
    embed_cover: bool = True
    save_cover: bool = False

    # Look songs up on MusicBrainz for clean tags (album artist, release year,
    # track numbers, genre, MusicBrainz IDs) and Cover Art Archive covers.
    # Slower: MusicBrainz allows one lookup per second.
    musicbrainz: bool = False

    # Concurrency.
    threads: int = 4
    # Seconds between the start of two YouTube downloads, shared by all threads.
    # YouTube rate limits sessions that download too fast; 0 turns this off.
    delay: float = 3.0
    # When YouTube rate limits anyway: minutes to pause (doubles each time, up
    # to an hour) and how many pauses to sit out before saving the rest for
    # `tunevault retry`.
    rate_limit_pause: float = 10.0
    rate_limit_pauses: int = 4

    # Sign-in. One Netscape cookies.txt exported while signed in to youtube.com
    # (and optionally open.spotify.com) drives every private source.
    cookies_file: Path | None = None
    # Alternatively let yt-dlp read cookies straight from a browser profile,
    # e.g. "firefox" or "chrome:Profile 1". Used for YouTube only.
    cookies_from_browser: str | None = None

    # Official Spotify Web API (optional). Needs your own app at
    # developer.spotify.com; in Development Mode it only returns the contents of
    # playlists you own, and only for Premium accounts.
    spotify_client_id: str | None = None
    spotify_client_secret: str | None = None
    spotify_redirect_uri: str = "http://127.0.0.1:8898/callback"

    # History sources are long; cap how far back to read.
    history_limit: int = 200
    # Drop non-music videos (vlogs, tutorials...) from YouTube watch history.
    history_music_only: bool = True

    # For songs from YouTube (not YouTube Music), prefer the official YouTube Music
    # audio track when one matches, instead of ripping the music video's audio.
    prefer_ytmusic_audio: bool = True

    # Targets run by `tunevault sync`.
    sync: list[str] = field(default_factory=list)

    # Extra options passed straight to yt_dlp.YoutubeDL.
    yt_dlp_options: dict = field(default_factory=dict)

    @property
    def archive_path(self) -> Path:
        return self.output_dir / ".tunevault" / "archive.sqlite3"

    @property
    def state_dir(self) -> Path:
        return DATA_DIR


def find_config(explicit: Path | None) -> Path | None:
    if explicit:
        return explicit
    for candidate in (Path.cwd() / "tunevault.toml", CONFIG_DIR / "config.toml"):
        if candidate.is_file():
            return candidate
    return None


_PATH_FIELDS = {"output_dir", "cookies_file"}


def load(path: Path | None = None) -> tuple[Settings, Path | None]:
    settings = Settings()
    found = find_config(path)
    if found is None:
        return settings, None
    with open(found, "rb") as fh:
        raw = tomllib.load(fh)
    # Allow either a flat file or one grouped into [general]/[auth]/[spotify]/...
    flat: dict = {}
    for key, value in raw.items():
        if isinstance(value, dict) and key not in ("yt_dlp_options",):
            if key == "spotify":
                flat.update({f"spotify_{k}": v for k, v in value.items()})
            elif key == "history":
                flat.update({f"history_{k}": v for k, v in value.items()})
            else:
                flat.update(value)
        else:
            flat[key] = value
    known = {f.name for f in fields(Settings)}
    unknown = sorted(set(flat) - known)
    if unknown:
        raise ValueError(f"{found}: unknown setting(s): {', '.join(unknown)}")
    for key, value in flat.items():
        if key in _PATH_FIELDS and value is not None:
            value = Path(value).expanduser()
            if not value.is_absolute():
                value = (found.parent / value).resolve()
        setattr(settings, key, value)
    validate(settings)
    return settings, found


def validate(settings: Settings) -> None:
    if settings.format not in AUDIO_FORMATS:
        raise ValueError(f"format must be one of {', '.join(AUDIO_FORMATS)}")
    if settings.threads < 1:
        raise ValueError("threads must be at least 1")
    if settings.delay < 0 or settings.rate_limit_pause < 0 or settings.rate_limit_pauses < 0:
        raise ValueError("delay, rate_limit_pause and rate_limit_pauses can't be negative")
    from tunevault.download import check_template

    check_template(settings.filename)


EXAMPLE = """\
# tunevault configuration. Every key is optional.

output_dir = "~/Music/tunevault"
# File names. Either a preset or your own template; "/" makes folders.
#   flat               {artist} - {title}
#   artist-album       {album_artist}/{album}/{track} {title}
#   artist-year-album  {album_artist}/{year} - {album}/{track} {title}
#   plex               {album_artist}/{album} ({year})/{track} - {title}
# Fields: {artist} {title} {album} {album_artist} {year} {track} {disc} {genre} {playlist}
filename = "flat"
playlist_folders = false

# Cover art and tags
embed_cover = true
save_cover = false      # also write cover.jpg into each album folder
musicbrainz = false     # clean tags and covers from MusicBrainz (about 1 song a second)
format = "mp3"                      # mp3, m4a, opus or flac
bitrate = "192k"
threads = 4
delay = 3               # seconds between downloads; YouTube rate limits fast sessions
rate_limit_pause = 10   # minutes to pause if it happens anyway (doubles each time)
rate_limit_pauses = 4   # pauses before the rest is saved for `tunevault retry`

# Netscape-format cookies exported from a browser that is signed in to
# youtube.com (and open.spotify.com for Spotify Liked Songs / private playlists).
# Export ONLY those sites: a full browser export also carries every other login.
# cookies_file = "~/tunevault-cookies.txt"
# cookies_from_browser = "firefox"

# What `tunevault sync` downloads.
sync = [
    # "spotify:liked",
    # "spotify:playlists",
    # "ytm:liked",
    # "ytm:playlists",
    # "yt:playlists",
    # "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M",
]

[history]
limit = 200
music_only = true

[spotify]
# Optional: your own app from https://developer.spotify.com/dashboard
# client_id = ""
# client_secret = ""
redirect_uri = "http://127.0.0.1:8898/callback"
"""


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, Path):
        value = value.as_posix()
    if isinstance(value, list):
        return "[\n" + "".join(f"    {_toml_value(v)},\n" for v in value) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{k} = {_toml_value(v)}" for k, v in value.items()) + " }"
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def to_toml(settings: Settings) -> str:
    """Serialise settings back to the grouped TOML layout `load` reads."""
    top, history, spotify = [], [], []
    for f in fields(Settings):
        value = getattr(settings, f.name)
        if value is None or value == {}:
            continue
        if f.name.startswith("history_"):
            history.append(f"{f.name.removeprefix('history_')} = {_toml_value(value)}")
        elif f.name.startswith("spotify_"):
            spotify.append(f"{f.name.removeprefix('spotify_')} = {_toml_value(value)}")
        else:
            top.append(f"{f.name} = {_toml_value(value)}")
    out = ["# tunevault configuration", *top, "", "[history]", *history]
    if spotify:
        out += ["", "[spotify]", *spotify]
    return "\n".join(out) + "\n"


def save(settings: Settings, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_toml(settings), encoding="utf-8")
