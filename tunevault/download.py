"""Download audio with yt-dlp, name it, and tag it with cover art."""

from __future__ import annotations

import atexit
import base64
import os
import re
import shutil
import string
import tempfile
import threading
from pathlib import Path

import requests
import yt_dlp
from mutagen.flac import FLAC, Picture
from mutagen.id3 import (
    APIC,
    COMM,
    ID3,
    TALB,
    TCON,
    TDRC,
    TIT2,
    TPE1,
    TPE2,
    TPOS,
    TRCK,
    TSRC,
    TXXX,
    UFID,
    ID3NoHeaderError,
)
from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm
from mutagen.oggopus import OggOpus

from tunevault.config import Settings
from tunevault.models import Track

_BAD = re.compile(r'[<>"/\\|?*\x00-\x1f]')

# Named layouts for `filename`. A "/" in a template makes folders.
PRESETS = {
    "flat": "{artist} - {title}",
    "artist-album": "{album_artist}/{album}/{track} {title}",
    "artist-year-album": "{album_artist}/{year} - {album}/{track} {title}",
    "plex": "{album_artist}/{album} ({year})/{track} - {title}",
}
FIELDS = ("artist", "title", "album", "album_artist", "year", "track", "track_number",
          "disc", "playlist", "genre")
SINGLES = "Singles"  # folder name used when a song has no album


def sanitize(name: str, max_len: int = 180) -> str:
    name = name.replace(":", "-").replace('"', "'")
    name = re.sub("[\u2018\u2019]", "'", name)  # curly apostrophes (MusicBrainz style) to plain
    name = _BAD.sub("", name).strip().rstrip(".")
    return name[:max_len].rstrip() or "untitled"


def template_for(name: str) -> str:
    return PRESETS.get(name.strip(), name)


def check_template(name: str) -> None:
    template = template_for(name)
    try:
        used = {f for _, f, _, _ in string.Formatter().parse(template) if f}
    except ValueError as exc:
        raise ValueError(f"filename template is malformed: {exc}") from exc
    unknown = sorted(used - set(FIELDS))
    if unknown:
        raise ValueError(f"unknown field(s) in filename: {', '.join(unknown)}. "
                         f"Use {' '.join('{' + f + '}' for f in FIELDS)} or a preset: {', '.join(PRESETS)}")
    if "title" not in used:
        raise ValueError("filename must include {title}")


def _tidy(text: str) -> str:
    text = re.sub(r"\(\s*\)|\[\s*\]", "", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip(" -_.")


def render_name(template: str, track: Track, playlist: str | None = None) -> str:
    """Relative path (with "/" between folders) for a track, without extension."""
    track_no = f"{track.track_number:02d}" if track.track_number else ""
    values = {
        "artist": track.artist,
        "title": track.title,
        "album": track.album or "",
        "album_artist": track.album_artist or (track.artists[0] if track.artists else ""),
        "year": track.year or "",
        "track": track_no,
        "track_number": track_no,
        "disc": str(track.disc_number or ""),
        "playlist": playlist or "",
        "genre": track.genre or "",
    }
    segments = template_for(template).replace("\\", "/").split("/")
    parts = []
    for i, seg in enumerate(segments):
        vals = values
        if i < len(segments) - 1 and not values["album"]:
            vals = {**values, "album": SINGLES}
        text = _tidy(seg.format_map(vals))
        if text:
            parts.append(sanitize(text))
    return "/".join(parts) or "untitled"


def js_runtimes() -> dict:
    """yt-dlp needs a JavaScript runtime to solve YouTube's player challenges."""
    found = {name: {} for name in ("deno", "node", "bun") if shutil.which(name)}
    return found or {"deno": {}}


def base_ydl_params(settings: Settings) -> dict:
    params: dict = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 5,
        "fragment_retries": 5,
        "js_runtimes": js_runtimes(),
    }
    if settings.cookies_file:
        params["cookiefile"] = str(settings.cookies_file)
    elif settings.cookies_from_browser:
        browser, _, profile = settings.cookies_from_browser.partition(":")
        params["cookiesfrombrowser"] = (browser, profile or None, None, None)
    params.update(settings.yt_dlp_options)
    return params


_cookie_copies = threading.local()
_cookie_files: list[Path] = []


def _private_cookiefile(src: str) -> str:
    """yt-dlp writes its cookie file back when it closes. Several threads doing
    that to one file at once corrupts it, so each thread gets its own copy and
    the user's file is only ever read."""
    copies = getattr(_cookie_copies, "files", None)
    if copies is None:
        copies = _cookie_copies.files = {}
    if src not in copies:
        fd, tmp = tempfile.mkstemp(prefix="tunevault-cookies-", suffix=".txt")
        os.close(fd)
        shutil.copyfile(src, tmp)
        copies[src] = tmp
        _cookie_files.append(Path(tmp))
    return copies[src]


@atexit.register
def _remove_cookie_copies() -> None:
    for f in _cookie_files:
        f.unlink(missing_ok=True)


def open_ydl(params: dict) -> yt_dlp.YoutubeDL:
    """A YoutubeDL that never writes to the user's own cookies file."""
    src = params.get("cookiefile")
    if src and Path(src).is_file():
        params = {**params, "cookiefile": _private_cookiefile(str(src))}
    return yt_dlp.YoutubeDL(params)


# ----------------------------------------------------------------------- covers
class Covers:
    """Fetches cover art once per album and reuses it for every track on it.

    With MusicBrainz on, the cover comes from the Cover Art Archive for the exact
    release; otherwise (or when it has none) from the source's own artwork.
    """

    def __init__(self, musicbrainz=None):
        self.mb = musicbrainz
        self._cache: dict[str, tuple[bytes, str] | None] = {}
        self._lock = threading.Lock()

    def get(self, track: Track) -> tuple[bytes, str] | None:
        key = track.mb_release_id or track.cover_url
        if not key:
            return None
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        cover = None
        if track.mb_release_id and self.mb:
            for url in self.mb.cover_urls(track.mb_release_id, track.mb_release_group_id):
                cover = _download_image(url, self.mb.session)
                if cover:
                    break
        if cover is None:
            cover = _download_image(track.cover_url)
        with self._lock:
            self._cache[key] = cover
        return cover


def _download_image(url: str | None, session=None) -> tuple[bytes, str] | None:
    if not url:
        return None
    try:
        r = (session or requests).get(url, timeout=30)
        r.raise_for_status()
    except requests.RequestException:
        return None
    mime = r.headers.get("content-type", "image/jpeg").split(";")[0]
    if not mime.startswith("image/"):
        return None
    return r.content, mime


def save_cover_file(audio: Path, cover: tuple[bytes, str], in_folder: bool) -> Path:
    """cover.jpg in an album folder, or "Song.jpg" next to the song in a flat layout."""
    ext = ".png" if cover[1] == "image/png" else ".jpg"
    dest = audio.parent / f"cover{ext}" if in_folder else audio.with_name(audio.stem + ext)
    if not dest.exists():
        dest.write_bytes(cover[0])
    return dest


# -------------------------------------------------------------------- download
class Downloader:
    def __init__(self, settings: Settings, covers: Covers | None = None):
        self.settings = settings
        self.base_params = base_ydl_params(settings)
        self.covers = covers or Covers()

    def target_for(self, track: Track, dest_dir: Path, playlist: str | None = None) -> Path:
        rel = render_name(self.settings.filename, track, playlist)
        return dest_dir / f"{rel}.{self.settings.format}"

    def fetch(self, track: Track, dest_dir: Path, playlist: str | None = None) -> Path:
        """Download `track.video_id` to dest_dir and return the final file path."""
        if not track.video_id:
            raise ValueError(f"no video to download for {track.display}")
        fmt = self.settings.format
        target = self.target_for(track, dest_dir, playlist)
        if target.exists():
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        stem = target.name[: -len(fmt) - 1]

        quality = "0" if fmt == "flac" else self.settings.bitrate.rstrip("kK")
        params = {
            **self.base_params,
            "format": "bestaudio[ext=m4a]/bestaudio/best" if fmt == "m4a" else "bestaudio/best",
            # yt-dlp reads % as a template marker, so escape it in real names.
            "outtmpl": str(target.parent / f"{stem.replace('%', '%%')}.%(ext)s"),
            "overwrites": False,
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": fmt, "preferredquality": quality},
            ],
        }
        url = f"https://music.youtube.com/watch?v={track.video_id}"
        with open_ydl(params) as ydl:
            ydl.download([url])
        if not target.exists():
            raise RuntimeError(f"yt-dlp finished but {target.name} is missing")
        self.finish(target, track, in_folder=target.parent != dest_dir)
        return target

    def finish(self, path: Path, track: Track, in_folder: bool, source: bool = True) -> None:
        """Tag a file and handle its cover art. Best effort: the audio is what matters."""
        s = self.settings
        cover = self.covers.get(track) if (s.embed_cover or s.save_cover) else None
        try:
            tag(path, track, cover if s.embed_cover else None, source=source)
        except Exception:
            pass
        if cover and s.save_cover:
            try:
                save_cover_file(path, cover, in_folder)
            except OSError:
                pass


# ------------------------------------------------------------------------ tags
# Tag names MusicBrainz Picard uses, so other players and tools recognise them.
_MB_TXXX = {
    "mb_release_id": "MusicBrainz Album Id",
    "mb_release_group_id": "MusicBrainz Release Group Id",
}
_MB_MP4 = {
    "mb_recording_id": "MusicBrainz Track Id",
    "mb_release_id": "MusicBrainz Album Id",
    "mb_release_group_id": "MusicBrainz Release Group Id",
}
_MB_VORBIS = {
    "mb_recording_id": "musicbrainz_trackid",
    "mb_release_id": "musicbrainz_albumid",
    "mb_release_group_id": "musicbrainz_releasegroupid",
}


def _source_url(track: Track) -> str | None:
    if track.origin.value == "spotify":
        return f"https://open.spotify.com/track/{track.source_id}"
    if track.video_id:
        return f"https://music.youtube.com/watch?v={track.video_id}"
    return None


def _num(n: int | None, total: int | None) -> str:
    return f"{n}/{total}" if n and total else str(n)


def tag(path: Path, track: Track, cover: tuple[bytes, str] | None = None, source: bool = True) -> None:
    source_url = _source_url(track) if source else None
    ext = path.suffix.lower()
    if ext == ".mp3":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        tags.add(TIT2(encoding=3, text=track.title))
        # ID3v2.3 has no real multi-value frames (they get joined with "/"), so
        # write the joined name players expect and keep the main artist in TPE2.
        tags.add(TPE1(encoding=3, text=track.artist or "Unknown Artist"))
        if track.album:
            tags.add(TALB(encoding=3, text=track.album))
        album_artist = track.album_artist or (track.artists[0] if track.artists else None)
        if album_artist:
            tags.add(TPE2(encoding=3, text=album_artist))
        if track.track_number:
            tags.add(TRCK(encoding=3, text=_num(track.track_number, track.track_total)))
        if track.disc_number:
            tags.add(TPOS(encoding=3, text=_num(track.disc_number, track.disc_total)))
        if track.year:
            tags.add(TDRC(encoding=3, text=track.year))
        if track.isrc:
            tags.add(TSRC(encoding=3, text=track.isrc))
        if track.genre:
            tags.add(TCON(encoding=3, text=track.genre))
        if track.mb_recording_id:
            tags.add(UFID(owner="http://musicbrainz.org", data=track.mb_recording_id.encode()))
        for attr, desc in _MB_TXXX.items():
            if getattr(track, attr):
                tags.add(TXXX(encoding=3, desc=desc, text=getattr(track, attr)))
        if track.mb_artist_ids:
            tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=track.mb_artist_ids))
        if source_url:
            tags.add(COMM(encoding=3, lang="eng", desc="source", text=source_url))
        if cover:
            tags.delall("APIC")
            tags.add(APIC(encoding=3, mime=cover[1], type=3, desc="Cover", data=cover[0]))
        tags.save(path, v2_version=3)
    elif ext == ".m4a":
        mp4 = MP4(path)
        mp4["\xa9nam"] = [track.title]
        mp4["\xa9ART"] = [track.artist]
        if track.album:
            mp4["\xa9alb"] = [track.album]
        if track.album_artist:
            mp4["aART"] = [track.album_artist]
        if track.year:
            mp4["\xa9day"] = [track.year]
        if track.genre:
            mp4["\xa9gen"] = [track.genre]
        if track.track_number:
            mp4["trkn"] = [(track.track_number, track.track_total or 0)]
        if track.disc_number:
            mp4["disk"] = [(track.disc_number, track.disc_total or 0)]
        for attr, name in _MB_MP4.items():
            if getattr(track, attr):
                mp4[f"----:com.apple.iTunes:{name}"] = [MP4FreeForm(getattr(track, attr).encode())]
        if source_url:
            mp4["\xa9cmt"] = [source_url]
        if cover:
            kind = MP4Cover.FORMAT_PNG if cover[1] == "image/png" else MP4Cover.FORMAT_JPEG
            mp4["covr"] = [MP4Cover(cover[0], imageformat=kind)]
        mp4.save()
    elif ext in (".opus", ".flac"):
        audio = OggOpus(path) if ext == ".opus" else FLAC(path)
        audio["title"] = track.title
        audio["artist"] = track.artists or ["Unknown Artist"]
        if track.album:
            audio["album"] = track.album
        if track.album_artist:
            audio["albumartist"] = track.album_artist
        if track.year:
            audio["date"] = track.year
        if track.genre:
            audio["genre"] = track.genre
        if track.track_number:
            audio["tracknumber"] = str(track.track_number)
        if track.track_total:
            audio["tracktotal"] = str(track.track_total)
        if track.disc_number:
            audio["discnumber"] = str(track.disc_number)
        if track.isrc:
            audio["isrc"] = track.isrc
        for attr, key in _MB_VORBIS.items():
            if getattr(track, attr):
                audio[key] = getattr(track, attr)
        if track.mb_artist_ids:
            audio["musicbrainz_artistid"] = track.mb_artist_ids
        if source_url:
            audio["comment"] = source_url
        if cover:
            pic = Picture()
            pic.type, pic.mime, pic.data = 3, cover[1], cover[0]
            if ext == ".flac":
                audio.clear_pictures()
                audio.add_picture(pic)
            else:
                audio["metadata_block_picture"] = [base64.b64encode(pic.write()).decode()]
        audio.save()
