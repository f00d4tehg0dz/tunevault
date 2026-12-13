"""Download audio with yt-dlp and tag it with the source's metadata."""

from __future__ import annotations

import base64
import re
import shutil
from pathlib import Path

import requests
import yt_dlp
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, COMM, ID3, TALB, TDRC, TIT2, TPE1, TPOS, TRCK, TSRC, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus

from tunevault.config import Settings
from tunevault.models import Track

_BAD = re.compile(r'[<>"/\\|?*\x00-\x1f]')


def sanitize(name: str, max_len: int = 180) -> str:
    name = name.replace(":", "-").replace('"', "'")
    name = _BAD.sub("", name).strip().rstrip(".")
    return name[:max_len].rstrip() or "untitled"


def render_name(template: str, track: Track, playlist: str | None = None) -> str:
    values = {
        "artist": track.artist,
        "title": track.title,
        "album": track.album or "",
        "track_number": f"{track.track_number:02d}" if track.track_number else "",
        "playlist": playlist or "",
        "year": track.year or "",
    }
    return sanitize(template.format_map(values))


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


class Downloader:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.base_params = base_ydl_params(settings)

    def fetch(self, track: Track, dest_dir: Path, playlist: str | None = None) -> Path:
        """Download `track.video_id` to dest_dir and return the final file path."""
        if not track.video_id:
            raise ValueError(f"no video to download for {track.display}")
        fmt = self.settings.format
        dest_dir.mkdir(parents=True, exist_ok=True)
        stem = render_name(self.settings.filename, track, playlist)
        target = dest_dir / f"{stem}.{fmt}"
        if target.exists():
            return target

        quality = "0" if fmt == "flac" else self.settings.bitrate.rstrip("kK")
        params = {
            **self.base_params,
            "format": "bestaudio[ext=m4a]/bestaudio/best" if fmt == "m4a" else "bestaudio/best",
            "outtmpl": str(dest_dir / f"{stem}.%(ext)s"),
            "overwrites": False,
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": fmt, "preferredquality": quality},
            ],
        }
        url = f"https://music.youtube.com/watch?v={track.video_id}"
        with yt_dlp.YoutubeDL(params) as ydl:
            ydl.download([url])
        if not target.exists():
            raise RuntimeError(f"yt-dlp finished but {target.name} is missing")
        try:
            tag(target, track)
        except Exception:  # tagging is best effort; the audio is what matters
            pass
        return target


def _cover(url: str | None) -> tuple[bytes, str] | None:
    if not url:
        return None
    try:
        r = requests.get(url, timeout=20)
        r.raise_for_status()
    except requests.RequestException:
        return None
    mime = r.headers.get("content-type", "image/jpeg").split(";")[0]
    if not mime.startswith("image/"):
        return None
    return r.content, mime


def tag(path: Path, track: Track) -> None:
    cover = _cover(track.cover_url)
    source = (f"https://open.spotify.com/track/{track.source_id}"
              if track.origin.value == "spotify"
              else f"https://music.youtube.com/watch?v={track.video_id}")
    ext = path.suffix.lower()
    if ext == ".mp3":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        tags.add(TIT2(encoding=3, text=track.title))
        tags.add(TPE1(encoding=3, text=track.artists or ["Unknown Artist"]))
        if track.album:
            tags.add(TALB(encoding=3, text=track.album))
        if track.track_number:
            tags.add(TRCK(encoding=3, text=str(track.track_number)))
        if track.disc_number:
            tags.add(TPOS(encoding=3, text=str(track.disc_number)))
        if track.year:
            tags.add(TDRC(encoding=3, text=track.year))
        if track.isrc:
            tags.add(TSRC(encoding=3, text=track.isrc))
        tags.add(COMM(encoding=3, lang="eng", desc="source", text=source))
        if cover:
            tags.add(APIC(encoding=3, mime=cover[1], type=3, desc="Cover", data=cover[0]))
        tags.save(path, v2_version=3)
    elif ext == ".m4a":
        mp4 = MP4(path)
        mp4["\xa9nam"] = [track.title]
        mp4["\xa9ART"] = [track.artist]
        if track.album:
            mp4["\xa9alb"] = [track.album]
        if track.year:
            mp4["\xa9day"] = [track.year]
        if track.track_number:
            mp4["trkn"] = [(track.track_number, 0)]
        if track.disc_number:
            mp4["disk"] = [(track.disc_number, 0)]
        mp4["\xa9cmt"] = [source]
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
        if track.year:
            audio["date"] = track.year
        if track.track_number:
            audio["tracknumber"] = str(track.track_number)
        if track.isrc:
            audio["isrc"] = track.isrc
        audio["comment"] = source
        if cover:
            pic = Picture()
            pic.type, pic.mime, pic.data = 3, cover[1], cover[0]
            if ext == ".flac":
                audio.clear_pictures()
                audio.add_picture(pic)
            else:
                audio["metadata_block_picture"] = [base64.b64encode(pic.write()).decode()]
        audio.save()
