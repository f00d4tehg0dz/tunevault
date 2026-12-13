"""Resolve targets into collections, match, download, and write playlists."""

from __future__ import annotations

import dataclasses
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from tunevault import musicbrainz
from tunevault.config import Settings
from tunevault.download import Covers, Downloader, base_ydl_params, sanitize
from tunevault.library import Library, write_m3u
from tunevault.matching import Match, Matcher
from tunevault.models import Collection, Origin, Track
from tunevault.ratelimit import Gate, classify
from tunevault.sources.spotify import SpotifySource, make_api_client
from tunevault.sources.takeout import read_takeout
from tunevault.sources.youtube import YouTubeSource
from tunevault.sources.ytmusic import YTMusicSource

SPOTIFY_TOKEN = "spotify-token.json"


def kind_of(target: str) -> str:
    t = target.strip()
    low = t.lower()
    if low in ("retry", "retry:"):
        return "retry"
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
        "takeout:PATH retry"
    )


@dataclass
class Outcome:
    track: Track
    # "downloaded" | "exists" | "no-match" | "failed" | "deferred" | "planned" | "cancelled"
    # deferred: not tried because YouTube kept rate limiting; saved for `tunevault retry`.
    status: str
    path: Path | None = None
    detail: str = ""


@dataclass
class Report:
    collections: list[Collection] = field(default_factory=list)
    outcomes: list[Outcome] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)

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
        self.gate = Gate(0)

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
        if kind == "retry":
            return self.retry_collections()
        if kind == "youtube":
            return self.youtube.resolve(target, self.s.history_limit, self.s.history_music_only)
        path = Path(target.removeprefix("takeout:")).expanduser()
        return [read_takeout(path, self.ytmusic, self.s.history_music_only,
                             self.s.history_limit, self.s.threads)]

    def retry_collections(self) -> list[Collection]:
        """Songs that failed or were put off in earlier runs, grouped by playlist."""
        groups: dict[str, Collection] = {}
        for track, playlist, _info in self.library.retry_items():
            name = playlist or "Retry"
            col = groups.get(name)
            if col is None:
                col = groups[name] = Collection(name, track.origin, partial=True)
            col.tracks.append(track)
        return list(groups.values())

    # ---------------------------------------------------------------- per track
    def _needs_match(self, t: Track) -> bool:
        if not t.video_id:
            return True
        return (t.loose_video and self.s.prefer_ytmusic_audio
                and t.origin in (Origin.YOUTUBE, Origin.TAKEOUT, Origin.YTMUSIC))

    def _use(self, track: Track, match: Match) -> None:
        found = match.track
        track.video_id = found.video_id
        # Fill gaps in metadata from the YouTube Music result.
        if track.origin != Origin.SPOTIFY:
            track.album = track.album or found.album
            track.cover_url = found.cover_url or track.cover_url
            if found.artists and not found.loose_video:
                track.artists, track.title = found.artists, found.title

    def _searchable(self, track: Track) -> bool:
        title = track.title.strip().lower()
        return bool(title) and title not in ("[private video]", "[deleted video]", "private video",
                                             "deleted video")

    def _process(self, track: Track, dest: Path, playlist: str | None, dry_run: bool) -> Outcome:
        if self.gate.gave_up and not dry_run:
            return Outcome(track, "deferred", detail="YouTube rate limit, saved for retry")
        existing = self.library.existing(track)
        if existing:
            return Outcome(track, "exists", existing)
        alternates: list[Match] | None = None
        if self._needs_match(track):
            ranked = self.matcher.candidates(track)
            if ranked:
                self._use(track, ranked[0])
                alternates = ranked[1:]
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
        return self._download(track, dest, playlist, alternates)

    def _download(self, track: Track, dest: Path, playlist: str | None,
                  alternates: list[Match] | None) -> Outcome:
        tried: set[str] = set()
        network_retries = 0
        note = ""
        while True:
            if not self.gate.wait_turn():
                return Outcome(track, "cancelled")
            try:
                path = self.downloader.fetch(track, dest, playlist)
            except Exception as exc:  # one bad video must not stop the run
                detail = _short(exc)
                kind = classify(str(exc))
                if kind == "rate-limit":
                    if self.gate.rate_limited():
                        continue  # every worker waits, then this song goes again
                    return Outcome(track, "deferred", detail="YouTube rate limit, saved for retry")
                if kind == "network" and network_retries < 2:
                    network_retries += 1
                    if self.gate.cancel.wait(20 * network_retries):
                        return Outcome(track, "cancelled")
                    continue
                if kind == "unavailable" and self._searchable(track):
                    tried.add(track.video_id or "")
                    if alternates is None:
                        alternates = self.matcher.candidates(track, thorough=True)
                    nxt = next((m for m in alternates if m.track.video_id not in tried), None)
                    if nxt is None and len(tried) == 1:
                        # The first list came from a quick search; look wider once.
                        alternates = self.matcher.candidates(track, thorough=True)
                        nxt = next((m for m in alternates if m.track.video_id not in tried), None)
                    if nxt is not None and len(tried) < 5:
                        track.video_id = nxt.track.video_id
                        note = f"first pick unavailable, used {track.video_id}"
                        continue
                return Outcome(track, "failed", detail=detail)
            self.library.record(track, path)
            return Outcome(track, "downloaded", path, detail=note)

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
            cancel: threading.Event | None = None,
            on_notice: Callable[[str], None] | None = None) -> Report:
        report = Report()
        cancel = cancel or threading.Event()

        def notice(msg: str) -> None:
            report.notices.append(msg)
            if on_notice:
                on_notice(msg)

        self.gate = Gate(self.s.delay, self.s.rate_limit_pause, self.s.rate_limit_pauses,
                         cancel=cancel, on_notice=notice)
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
                original = dataclasses.replace(t, artists=list(t.artists))
                out = self._process(t, dest, col.name, dry_run)
                if not dry_run:
                    self._remember(original, col.name, out)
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

            if self.s.write_m3u and not dry_run and (len(col.tracks) > 1 or col.partial):
                paths = [p for p in files if p]
                if paths and not (col.partial and col.name == "Retry"):
                    write_m3u(self.s.output_dir / "Playlists" / f"{sanitize(col.name)}.m3u8", paths,
                              append=col.partial)

        if not dry_run:
            self._write_failures(report)
        return report

    def _remember(self, original: Track, playlist: str | None, out: Outcome) -> None:
        """Keep the retry list current: add what failed, drop what's now on disk."""
        try:
            if out.status in ("failed", "deferred"):
                self.library.save_retry(original, playlist, out.status, out.detail)
            elif out.status in ("downloaded", "exists"):
                self.library.clear_retry(original)
        except Exception:  # the retry list is a convenience; never stop a run for it
            pass

    def _write_failures(self, report: Report) -> None:
        bad = [o for o in report.outcomes if o.status in ("failed", "no-match", "deferred")]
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
