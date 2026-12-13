from pathlib import Path

import pytest

from tunevault import config as cfg
from tunevault.download import render_name, sanitize
from tunevault.engine import kind_of
from tunevault.library import Library, write_m3u
from tunevault.matching import base_title, score
from tunevault.models import Origin, Track, normalize
from tunevault.sources.youtube import entry_to_track, split_title


def t(title, artists, duration=None, loose=False):
    return Track(title, artists, Origin.YTMUSIC, title, duration=duration, loose_video=loose)


def test_kind_of():
    assert kind_of("https://open.spotify.com/playlist/3cEYpjA9oz9GiPac4AsH4n") == "spotify"
    assert kind_of("spotify:liked") == "spotify"
    assert kind_of("https://music.youtube.com/playlist?list=PL1") == "ytmusic"
    assert kind_of("ytm:history") == "ytmusic"
    assert kind_of("https://youtu.be/dQw4w9WgXcQ") == "youtube"
    assert kind_of("yt:history") == "youtube"
    assert kind_of("takeout:C:/x/watch-history.json") == "takeout"
    with pytest.raises(ValueError):
        kind_of("https://example.com/song")


def test_normalize_drops_noise():
    assert normalize("Blur - Song 2 (Official Video)") == "blur song 2"
    assert normalize("Beyoncé feat. JAY-Z") == normalize("Beyonce JAY Z")


def test_base_title():
    assert base_title("Bitter Sweet Symphony - Remastered 2016") == "Bitter Sweet Symphony"
    assert base_title("Hold On - From 'Some Film'") == "Hold On"
    assert base_title("Taratata (with Grimes)") == "Taratata"


def test_score_prefers_right_song():
    want = t("Song 2", ["Blur"], 122)
    good = t("Song 2", ["Blur"], 121)
    live = t("Song 2 (Live at Wembley)", ["Blur"], 150)
    other = t("Song 2", ["Some Cover Band"], 122)
    assert score(want, good) > 90
    assert score(want, good) > score(want, live)
    assert score(want, good) > score(want, other)


def test_score_penalises_wrong_length():
    want = t("Intro", ["Artist"], 60)
    assert score(want, t("Intro", ["Artist"], 300)) < 72


def test_split_title():
    assert split_title("Blur - Song 2 (Official Music Video)", "Blur") == ("Blur", "Song 2")
    assert split_title("Song 2", "Blur - Topic") == ("Blur", "Song 2")
    assert split_title("Kill Bill", "SZAVEVO") == ("SZA", "Kill Bill")


def test_entry_to_track_skips_private():
    assert entry_to_track({"id": "x", "title": "[Private video]"}) is None
    tr = entry_to_track({"id": "abc", "title": "Song 2", "channel": "Blur - Topic", "duration": 122})
    assert tr.artists == ["Blur"] and not tr.loose_video and tr.video_id == "abc"


def test_sanitize_and_render():
    assert sanitize('AC/DC: "Back" <In> Black?') == "ACDC- 'Back' In Black"
    tr = Track("Title", ["A", "B"], Origin.SPOTIFY, "id", album="Al", track_number=3)
    assert render_name("{artist} - {title}", tr) == "A, B - Title"
    assert render_name("{album}/{track_number} {title}", tr) == "Al/03 Title"


def test_library_recognises_existing_files(tmp_path: Path):
    (tmp_path / "Blur - Song 2.mp3").write_bytes(b"x")
    (tmp_path / "Anyma, Grimes - Taratata (with Grimes).mp3").write_bytes(b"x")
    lib = Library(tmp_path, tmp_path / ".tunevault" / "a.sqlite3")
    assert lib.existing(Track("Song 2", ["Blur"], Origin.SPOTIFY, "1"))
    assert lib.existing(Track("Taratata (with Grimes)", ["Anyma", "Grimes"], Origin.SPOTIFY, "2"))
    assert lib.existing(Track("Other", ["Blur"], Origin.SPOTIFY, "3")) is None
    new = tmp_path / "x.mp3"
    new.write_bytes(b"x")
    song = Track("Brand New", ["Someone"], Origin.YTMUSIC, "vid")
    lib.record(song, new)
    assert lib.existing(song) == new
    assert lib.rows("Brand")[0]["key"] == "ytmusic:vid"
    lib.close()


def test_m3u_relative(tmp_path: Path):
    song = tmp_path / "a.mp3"
    song.write_bytes(b"x")
    m3u = tmp_path / "Playlists" / "p.m3u8"
    write_m3u(m3u, [song])
    assert m3u.read_text(encoding="utf-8").splitlines() == ["#EXTM3U", "../a.mp3"]


def test_config_round_trip(tmp_path: Path):
    s = cfg.Settings()
    s.output_dir = tmp_path / "music"
    s.sync = ["spotify:liked", "ytm:playlists"]
    s.history_limit = 50
    s.spotify_client_id = "abc"
    path = tmp_path / "c.toml"
    cfg.save(s, path)
    loaded, found = cfg.load(path)
    assert found == path and loaded == s


def test_config_rejects_unknown(tmp_path: Path):
    path = tmp_path / "c.toml"
    path.write_text('nope = 1\n', encoding="utf-8")
    with pytest.raises(ValueError):
        cfg.load(path)
