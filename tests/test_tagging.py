import shutil
import subprocess
from pathlib import Path

import pytest

from tunevault import config as cfg
from tunevault.download import check_template, render_name, tag
from tunevault.models import Origin, Track
from tunevault.musicbrainz import MBMatch, MusicBrainz, apply
from tunevault.organize import organize, read_track


def song(**kw) -> Track:
    base = dict(title="Seven Nation Army", artists=["The White Stripes"], origin=Origin.SPOTIFY,
                source_id="x", album="Elephant", track_number=1, year="2003")
    base.update(kw)
    return Track(**base)


def test_presets_and_folders():
    t = song()
    assert render_name("flat", t) == "The White Stripes - Seven Nation Army"
    assert render_name("artist-album", t) == "The White Stripes/Elephant/01 Seven Nation Army"
    assert render_name("plex", t) == "The White Stripes/Elephant (2003)/01 - Seven Nation Army"


def test_missing_fields_are_tidied():
    t = song(album=None, track_number=None, year=None, artists=["Anyma", "Grimes"], title="Taratata")
    # No album: the folder becomes "Singles"; no year: no empty "()"; no track: no leading number.
    assert render_name("plex", t) == "Anyma/Singles/Taratata"
    assert render_name("artist-year-album", t) == "Anyma/Singles/Taratata"


def test_check_template():
    check_template("plex")
    check_template("{artist}/{title}")
    with pytest.raises(ValueError):
        check_template("{artist}/{song}")
    with pytest.raises(ValueError):
        check_template("{artist}")
    s = cfg.Settings()
    s.filename = "{nope}"
    with pytest.raises(ValueError):
        cfg.validate(s)


def match(**kw) -> MBMatch:
    base = dict(score=100, recording_id="rec", title="Seven Nation Army", artists=["The White Stripes"],
                artist_ids=["art"], artist_credit="The White Stripes", release_id="rel",
                release_group_id="rg", album="Elephant", album_artist="The White Stripes",
                date="2003-04-01", track_number=1, track_total=14, disc_number=1, tags=["garage rock"])
    base.update(kw)
    return MBMatch(**base)


def test_apply_keeps_spotify_and_fills_gaps():
    t = song(title="Seven Nation Army - Remastered")
    apply(t, match(), override=False)
    assert t.title == "Seven Nation Army - Remastered"  # Spotify's own title stays
    assert t.album_artist == "The White Stripes" and t.track_total == 14 and t.genre == "Garage Rock"
    assert t.mb_release_id == "rel"


def test_apply_skips_album_ids_for_a_different_album():
    t = song(album="Greatest Hits Live")
    apply(t, match(), override=False)
    assert t.mb_recording_id == "rec" and t.mb_release_id is None and t.album == "Greatest Hits Live"


def test_apply_override_for_messy_sources():
    t = song(title="The White Stripes - Seven Nation Army (Official Video)", origin=Origin.YOUTUBE,
             album=None, track_number=None, year=None)
    apply(t, match(), override=True)
    assert (t.title, t.album, t.year, t.track_number) == ("Seven Nation Army", "Elephant", "2003", 1)


def test_cover_urls():
    assert MusicBrainz.cover_urls("rel", "rg") == [
        "https://coverartarchive.org/release/rel/front-1200",
        "https://coverartarchive.org/release-group/rg/front-1200",
    ]


@pytest.fixture
def mp3(tmp_path: Path) -> Path:
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    out = tmp_path / "music" / "The White Stripes, Jack White - Seven Nation Army.mp3"
    out.parent.mkdir()
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                    "-t", "1", "-q:a", "9", str(out)], check=True)
    return out


def test_tags_round_trip(mp3: Path):
    t = song(artists=["The White Stripes", "Jack White"], track_total=14, album_artist="The White Stripes")
    t.mb_recording_id = "rec"
    tag(mp3, t, cover=(b"\xff\xd8fakejpeg", "image/jpeg"))
    back = read_track(mp3)
    assert back.artists == ["The White Stripes", "Jack White"]
    assert (back.album, back.album_artist, back.track_number, back.track_total, back.year) == (
        "Elephant", "The White Stripes", 1, 14, "2003")


def test_organize_plan_then_apply(mp3: Path, tmp_path: Path):
    root = mp3.parent
    tag(mp3, song(album_artist="The White Stripes"))
    playlists = root / "Playlists"
    playlists.mkdir()
    (playlists / "mix.m3u8").write_text(f"#EXTM3U\n../{mp3.name}\n", encoding="utf-8")
    s = cfg.Settings()
    s.output_dir = root

    plan = organize(s, root, template="artist-album")
    assert [i.status for i in plan] == ["move"] and mp3.exists()  # preview changes nothing

    done = organize(s, root, template="artist-album", apply=True)
    new = root / "The White Stripes" / "Elephant" / "01 Seven Nation Army.mp3"
    assert done[0].status == "move" and new.exists() and not mp3.exists()
    assert (playlists / "mix.m3u8").read_text(encoding="utf-8").splitlines()[1] == \
        "../The White Stripes/Elephant/01 Seven Nation Army.mp3"
    again = organize(s, root, template="artist-album")
    assert [i.status for i in again] == ["ok"]
