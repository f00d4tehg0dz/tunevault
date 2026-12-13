"""Resolve targets into collections, match, download, and write playlists."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from tunevault import musicbrainz
from tunevault.config import Settings
from tunevault.download import Covers, Downloader, base_ydl_params, sanitize
from tunevault.library import Library, write_m3u
from tunevault.matching import Matcher
from tunevault.models import Collection, Origin, Track
from tunevault.sources.spotify import SpotifySource, make_api_client
from tunevault.sources.takeout import read_takeout
from tunevault.sources.youtube import YouTubeSource
from tunevault.sources.ytmusic import YTMusicSource

SPOTIFY_TOKEN = "spotify-token.json"


def kind_of(target: str) -> str:
    t = target.strip()
    low = t.lower()
    if low.startswith("spotify:") or "open.spotify.com" in low:
        return "spotify"
    if low.startswith("ytm:") or "music.youtube.com" in low:
        return "ytmusic"
    if low.startswith("yt:") or "youtube.com" in low or "youtu.be" in low:
        return "youtube"
    if low.startswith("takeout:") or low.endswith(".json"):
        return "takeout"
    raise ValueError(
        f"don't know what {target!r} is. Use a Spotify / YouTube / YouTube Music link or "
        "one of: spotify:liked spotify:playlists spotify:albums ytm:liked ytm:playlists "
        "ytm:songs ytm:albums ytm:history yt:liked yt:watchlater yt:playlists yt:history "
        "takeout:PATH"
    )


@dataclass
class Outcome:
    track: Track
    status: str  # "downloaded" | "exists" | "no-match" | "failed" | "planned" | "cancelled"
    path: Path | None = None
    detail: str = ""


@dataclass
class Report:
    collections: list[Collection] = field(default_factory=list)
    outcomes: list[Outcome] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def count(self, status: str) -> int:
        return sum(1 for o in self.outcomes if o.status == status)


class Engine:
    def __init__(self, settings: Settings):
        self.s = settings
        self.ytmusic = YTMusicSource(settings.cookies_file)
        self.youtube = YouTubeSource(base_ydl_params(settings), self.ytmusic, settings.threads)
        self._spotify: SpotifySource | None = None
        self.matcher = Matcher(self.ytmusic)
        self.mb = musicbrainz.MusicBrainz() if settings.musicbrainz else None
        self.downloader = Downloader(settings, Covers(self.mb))
        self.library = Library(settings.output_dir, settings.archive_path)

    @property
    def spotify(self) -> SpotifySource:
        if self._spotify is None:
            api = None
            if self.s.spotify_client_id:
                api = make_api_client(
                    self.s.spotify_client_id, self.s.spotify_client_secret,
                    self.s.spotify_redirect_uri, self.s.state_dir / SPOTIFY_TOKEN,
                )
            self._spotify = SpotifySource(self.s.cookies_file, api)
        return self._spotify

    # ------------------------------------------------------------------ resolve
    def resolve(self, target: str) -> list[Collection]:
        kind = kind_of(target)
        if kind == "spotify":
            return self.spotify.resolve(target)
        if kind == "ytmusic":
            return self.ytmusic.resolve(target, self.s.history_limit)
        if kind == "youtube":
            return self.youtube.resolve(target, self.s.history_limit, self.s.history_music_only)
        path = Path(target.removeprefix("takeout:")).expanduser()
        return [read_takeout(path, self.ytmusic, self.s.history_music_only,
                             self.s.history_limit, self.s.threads)]

    # ---------------------------------------------------------------- per track
    def _needs_match(self, t: Track) -> bool:
        if not t.video_id:
            return True
        return (t.loose_video and self.s.prefer_ytmusic_audio
                and t.origin in (Origin.YOUTUBE, Origin.TAKEOUT, Origin.YTMUSIC))

    def _process(self, track: Track, dest: Path, playlist: str | None, dry_run: bool) -> Outcome:
        existing = self.library.existing(track)
        if existing:
            return Outcome(track, "exists", existing)
        if self._needs_match(track):
            match = self.matcher.find(track)
            if match:
                found = match.track
                track.video_id = found.video_id
                # Fill gaps in metadata from the YouTube Music result.
                if track.origin != Origin.SPOTIFY:
                    track.album = track.album or found.album
                    track.cover_url = found.cover_url or track.cover_url
                    if found.artists and not found.loose_video:
                        track.artists, track.title = found.artists, found.title
                existing = self.library.existing(track)
                if existing:
                    return Outcome(track, "exists", existing)
            elif not track.video_id:
                return Outcome(track, "no-match", detail="nothing on YouTube Music scored high enough")
        if dry_run:
            return Outcome(track, "planned", detail=track.video_id or "")
        if self.mb:
            self._musicbrainz(track)
        target = self.downloader.target_for(track, dest, playlist)
        if target.exists():
            self.library.record(track, target)
            return Outcome(track, "exists", target)
        try:
            path = self.downloader.fetch(track, dest, playlist)
        except Exception as exc:  # one bad video must not stop the run
            return Outcome(track, "failed", detail=_short(exc))
        self.library.record(track, path)
        return Outcome(track, "downloaded", path)

    def _musicbrainz(self, track: Track) -> None:
        try:
            match = self.mb.lookup(track)
        except Exception:  # MusicBrainz being down should never stop a download
            return
        if match:
            musicbrainz.apply(track, match, override=musicbrainz.should_override(track))

    # --------------------------------------------------------------------- run
    def run(self, targets: list[str], dry_run: bool = False,
            on_collection: Callable[[Collection], None] | None = None,
            on_outcome: Callable[[Outcome], None] | None = None,
            cancel: threading.Event | None = None) -> Report:
        report = Report()
        cancel = cancel or threading.Event()
        for target in targets:
            if cancel.is_set():
                break
            try:
                cols = self.resolve(target)
            except Exception as exc:
                report.errors.append(f"{target}: {_short(exc)}")
                continue
            finally:
                report.errors.extend(f"{target}: {w}" for w in self.ytmusic.warnings)
                self.ytmusic.warnings.clear()
            report.collections.extend(cols)

        done: dict[str, Outcome] = {}  # same song in two playlists: fetch once
        lock = threading.Lock()
        for col in report.collections:
            if cancel.is_set():
                break
            if on_collection:
                on_collection(col)
            dest = self.s.output_dir
            if self.s.playlist_folders:
                dest = dest / sanitize(col.name)
            files: list[Path | None] = [None] * len(col.tracks)

            def work(i: int, t: Track, dest=dest, col=col) -> tuple[int, Outcome]:
                with lock:
                    prior = done.get(t.key)
                if prior:
                    return i, prior
                if cancel.is_set():
                    return i, Outcome(t, "cancelled")
                out = self._process(t, dest, col.name, dry_run)
                with lock:
                    done[t.key] = out
                return i, out

            with ThreadPoolExecutor(self.s.threads) as pool:
                futures = [pool.submit(work, i, t) for i, t in enumerate(col.tracks)]
                for fut in as_completed(futures):
                    i, out = fut.result()
                    files[i] = out.path
                    report.outcomes.append(out)
                    if on_outcome:
                        on_outcome(out)

            if self.s.write_m3u and not dry_run and len(col.tracks) > 1:
                paths = [p for p in files if p]
                if paths:
                    write_m3u(self.s.output_dir / "Playlists" / f"{sanitize(col.name)}.m3u8", paths)

        if not dry_run:
            self._write_failures(report)
        return report

    def _write_failures(self, report: Report) -> None:
        bad = [o for o in report.outcomes if o.status in ("failed", "no-match")]
        log = self.s.output_dir / ".tunevault" / "failed.txt"
        if not bad:
            return
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "w", encoding="utf-8") as fh:
            for o in bad:
                fh.write(f"{o.status}\t{o.track.display}\t{o.track.key}\t{o.detail}\n")

    def close(self) -> None:
        self.library.close()


def _short(exc: BaseException) -> str:
    msg = str(exc).strip().splitlines()
    text = msg[-1] if msg else type(exc).__name__
    return text.removeprefix("ERROR: ")[:300]
