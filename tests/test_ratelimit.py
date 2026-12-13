import threading
from pathlib import Path

from tunevault.config import Settings
from tunevault.engine import Engine
from tunevault.library import Library, write_m3u
from tunevault.matching import Match
from tunevault.models import Collection, Origin, Track
from tunevault.ratelimit import Gate, classify

RATE = ("ERROR: [youtube] abc: Video unavailable. This content isn't available, try again later. "
        "The current session has been rate-limited by YouTube for up to an hour.")
PRIVATE = "ERROR: [youtube] abc: Private video. If the owner of this video has granted you access, please sign in."
DNS = "ERROR: [youtube] abc: Unable to download API page: Failed to resolve 'www.youtube.com'"


def test_classify_real_messages():
    assert classify(RATE) == "rate-limit"  # checked before "unavailable"
    assert classify(PRIVATE) == "unavailable"
    assert classify("ERROR: [youtube] abc: This video is only available to Music Premium members") == "unavailable"
    assert classify("ERROR: [youtube] abc: Sign in to confirm your age.") == "unavailable"
    assert classify(DNS) == "network"
    assert classify("ffmpeg exited with code 1") == "other"


def test_gate_pauses_then_gives_up():
    notes = []
    gate = Gate(delay=0, pause=0, max_pauses=2, on_notice=notes.append)
    assert gate.rate_limited() and gate.rate_limited()
    assert not gate.rate_limited()
    assert gate.gave_up and len(notes) == 3
    assert gate.delay >= 2  # slows down after a rate limit


def test_gate_cancel_stops_waiting():
    cancel = threading.Event()
    gate = Gate(delay=0, pause=60, cancel=cancel)
    gate.rate_limited()  # pause for an hour
    cancel.set()
    assert gate.wait_turn() is False


class FakeDownloader:
    def __init__(self, errors):
        self.errors = errors  # video_id -> list of messages to raise, in order
        self.calls = []

    def target_for(self, track, dest, playlist=None):
        return dest / f"{track.display}.mp3"

    def fetch(self, track, dest, playlist=None):
        self.calls.append(track.video_id)
        queue = self.errors.get(track.video_id, [])
        if queue:
            raise RuntimeError(queue.pop(0))
        path = self.target_for(track, dest)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        return path


class FakeMatcher:
    def __init__(self, ids):
        self.ids = ids

    def candidates(self, want, thorough=False):
        return [Match(Track(want.title, want.artists, Origin.YTMUSIC, v, video_id=v), 90 - n)
                for n, v in enumerate(self.ids)]


def make_engine(tmp_path: Path, errors, ids=("v1", "v2"), pauses=2) -> Engine:
    s = Settings(output_dir=tmp_path, delay=0, rate_limit_pause=0, rate_limit_pauses=pauses,
                 threads=1, write_m3u=True)
    e = Engine.__new__(Engine)
    e.s, e.mb = s, None
    e.downloader = FakeDownloader(errors)
    e.matcher = FakeMatcher(list(ids))
    e.library = Library(tmp_path, s.archive_path)
    e.gate = Gate(0)

    class NoSources:
        warnings: list = []

    e.ytmusic = NoSources()
    return e


def song(n: int) -> Track:
    return Track(f"Song {n}", ["Artist"], Origin.SPOTIFY, f"id{n}", duration=200)


def test_private_video_falls_back_to_next_match(tmp_path: Path):
    e = make_engine(tmp_path, {"v1": [PRIVATE]})
    e.resolve = lambda target: [Collection("P", Origin.SPOTIFY, [song(1)])]
    report = e.run(["x"])
    assert e.downloader.calls == ["v1", "v2"]
    assert report.count("downloaded") == 1
    assert e.library.retry_count() == 0
    e.close()


def test_rate_limit_pauses_then_defers_and_retry_picks_up(tmp_path: Path):
    # v1 keeps hitting the rate limit: two pauses, then the run gives up.
    e = make_engine(tmp_path, {"v1": [RATE, RATE, RATE]}, ids=("v1",), pauses=2)
    tracks = [song(1), song(2), song(3)]
    e.resolve = lambda target: [Collection("Mix", Origin.SPOTIFY, list(tracks))]
    notes = []
    report = e.run(["x"], on_notice=notes.append)
    assert report.count("deferred") == 3 and report.count("failed") == 0
    assert len(notes) == 3 and "retry" in notes[-1]
    assert e.library.retry_count() == 3
    m3u = tmp_path / "Playlists" / "Mix.m3u8"
    write_m3u(m3u, [tmp_path / "old.mp3"])
    e.close()

    # Later: YouTube is happy again. `retry` downloads them and empties the list.
    e = make_engine(tmp_path, {}, ids=("v1",))
    cols = e.resolve("retry")
    assert [c.name for c in cols] == ["Mix"] and cols[0].partial
    assert [t.title for t in cols[0].tracks] == ["Song 1", "Song 2", "Song 3"]
    assert cols[0].tracks[0].video_id is None  # saved before matching, so it's matched again
    report = e.run(["retry"])
    assert report.count("downloaded") == 3
    assert e.library.retry_count() == 0
    lines = m3u.read_text(encoding="utf-8").splitlines()
    assert lines[1] == "../old.mp3" and len(lines) == 5  # added to, not replaced
    e.close()
