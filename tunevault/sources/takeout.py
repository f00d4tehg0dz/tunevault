"""Google Takeout import: YouTube and YouTube Music watch history.

Takeout (takeout.google.com > "YouTube and YouTube Music" > history, JSON
format) is the one complete record of what you played; the live history feeds
only go back so far. Entries from YouTube Music are kept as-is; plain YouTube
entries go through the same music filter as `yt:history`.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from tunevault.models import Collection, Origin, Track
from tunevault.sources.youtube import split_title
from tunevault.sources.ytmusic import YTMusicSource


def read_takeout(path: Path, ytmusic: YTMusicSource, music_only: bool, limit: int,
                 threads: int = 4) -> Collection:
    if path.suffix.lower() != ".json":
        raise ValueError("export your Takeout history in JSON format (watch-history.json)")
    entries = json.loads(path.read_text(encoding="utf-8"))
    seen: set[str] = set()
    tracks: list[Track] = []
    from_ytm: list[bool] = []
    for e in entries:
        url = e.get("titleUrl") or ""
        vid = (parse_qs(urlparse(url).query).get("v") or [None])[0]
        if not vid or vid in seen:
            continue
        seen.add(vid)
        title = (e.get("title") or "").removeprefix("Watched ").strip()
        channel = ((e.get("subtitles") or [{}])[0]).get("name", "")
        artist, song = split_title(title, channel)
        is_ytm = e.get("header") == "YouTube Music"
        tracks.append(Track(
            title=song, artists=[artist] if artist else [], origin=Origin.TAKEOUT,
            source_id=vid, video_id=vid, loose_video=not channel.endswith(" - Topic"),
        ))
        from_ytm.append(is_ytm)
        if limit and len(tracks) >= limit * (3 if music_only else 1):
            break  # over-read a little so the music filter still leaves ~limit songs

    if music_only:
        def keep(pair):
            track, ytm = pair
            return ytm or ytmusic.is_music(track.video_id)

        with ThreadPoolExecutor(threads * 2) as pool:
            flags = list(pool.map(keep, zip(tracks, from_ytm, strict=True)))
        tracks = [t for t, ok in zip(tracks, flags, strict=True) if ok]
    if limit:
        tracks = tracks[:limit]
    return Collection(f"Takeout - {path.stem}", Origin.TAKEOUT, tracks)
