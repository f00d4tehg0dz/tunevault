"""Rename, retag and add covers to music that is already on disk.

Works on any folder, not just files tunevault downloaded. Each file's tags are
read (or guessed from an "Artist - Title" file name when there are none),
optionally corrected from MusicBrainz, then the file is moved to the path the
naming template gives. Playlists in <folder>/Playlists and the download archive
are updated to follow the moves.

Nothing is changed unless `apply` is true; without it you get the plan.
"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import mutagen

from tunevault import musicbrainz
from tunevault.config import Settings
from tunevault.download import Covers, Downloader, render_name, save_cover_file, tag
from tunevault.library import AUDIO_EXT, Library
from tunevault.models import Origin, Track
from tunevault.sources.youtube import split_title

TAGGABLE = {".mp3", ".m4a", ".opus", ".flac"}
_SKIP_DIRS = {".tunevault", "Playlists"}


@dataclass
class Item:
    src: Path
    dest: Path
    track: Track
    status: str  # "move" | "ok" (already in place) | "conflict" | "error"
    matched: bool = False  # found on MusicBrainz
    note: str = ""

    def json(self, root: Path) -> dict:
        def rel(p: Path) -> str:
            try:
                return p.relative_to(root).as_posix()
            except ValueError:
                return str(p)

        return {"src": rel(self.src), "dest": rel(self.dest), "status": self.status,
                "matched": self.matched, "note": self.note,
                "artist": self.track.artist, "title": self.track.title, "album": self.track.album}


def _first(tags, key: str) -> str | None:
    value = tags.get(key) if tags else None
    if isinstance(value, list):
        value = value[0] if value else None
    return str(value).strip() if value not in (None, "") else None


def _number(text: str | None) -> tuple[int | None, int | None]:
    if not text:
        return None, None
    m = re.match(r"\s*(\d+)\s*(?:/\s*(\d+))?", text)
    if not m:
        return None, None
    return int(m.group(1)), int(m.group(2)) if m.group(2) else None


def _split_artists(values: list[str]) -> list[str]:
    """Undo the "A/B" joining ID3v2.3 does for several artists (but keep AC/DC)."""
    out: list[str] = []
    for value in values:
        parts = [p.strip() for p in str(value).split("/")]
        if len(parts) > 1 and all(len(p) >= 3 for p in parts):
            out.extend(parts)
        elif str(value).strip():
            out.append(str(value).strip())
    return out


def read_track(path: Path) -> Track:
    """A Track built from a file's own tags, falling back to its name."""
    try:
        audio = mutagen.File(path, easy=True)
    except Exception:
        audio = None
    tags = audio.tags if audio is not None else None
    title = _first(tags, "title")
    artists = _split_artists((tags.get("artist") if tags else None) or [])
    if not title or not artists:
        guess_artist, guess_title = split_title(path.stem, "")
        # Drop a leading track number like "03 " or "03 - " from the guess.
        guess_title = re.sub(r"^\d{1,3}\s*[-.]?\s+", "", guess_title)
        title = title or guess_title
        if not artists and guess_artist:
            artists = [a.strip() for a in re.split(r",|&| x | feat\.? ", guess_artist) if a.strip()]
    album_artist = _first(tags, "albumartist")
    # tunevault writes several artists as "A, B" with A as album artist; split that back.
    if len(artists) == 1 and album_artist and artists[0].startswith(album_artist + ", "):
        artists = [album_artist, *[a.strip() for a in artists[0][len(album_artist) + 2:].split(", ")]]
    track_no, track_total = _number(_first(tags, "tracknumber"))
    disc_no, disc_total = _number(_first(tags, "discnumber"))
    year = _first(tags, "date")
    return Track(
        title=title or path.stem,
        artists=artists,
        origin=Origin.LOCAL,
        source_id=str(path),
        album=_first(tags, "album"),
        album_artist=album_artist,
        duration=getattr(getattr(audio, "info", None), "length", None),
        isrc=_first(tags, "isrc"),
        track_number=track_no,
        track_total=track_total,
        disc_number=disc_no,
        disc_total=disc_total,
        year=year[:4] if year else None,
        genre=_first(tags, "genre"),
    )


def audio_files(root: Path) -> list[Path]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        for name in filenames:
            p = Path(dirpath) / name
            if p.suffix.lower() in AUDIO_EXT:
                out.append(p)
    return sorted(out)


def organize(settings: Settings, root: Path, *, template: str | None = None,
             use_musicbrainz: bool = False, covers: bool = False, apply: bool = False,
             on_item: Callable[[Item], None] | None = None,
             cancel: threading.Event | None = None) -> list[Item]:
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"{root} is not a folder")
    s = settings
    template = template or s.filename
    mb = musicbrainz.MusicBrainz() if use_musicbrainz else None
    tagger = Downloader(s, Covers(mb))
    library = Library(s.output_dir, s.archive_path) if apply else None
    cancel = cancel or threading.Event()
    items: list[Item] = []
    planned: set[Path] = set()
    moved: dict[Path, Path] = {}
    try:
        for src in audio_files(root):
            if cancel.is_set():
                break
            track = read_track(src)
            matched = False
            if mb and track.artists:
                try:
                    match = mb.lookup(track)
                except Exception:
                    match = None
                if match:
                    musicbrainz.apply(track, match, override=True)
                    matched = True
            rel = render_name(template, track)
            dest = root / f"{rel}{src.suffix.lower()}"
            if dest == src or (dest.exists() and dest.samefile(src)):
                item = Item(src, src, track, "ok", matched)
            elif dest.exists() or dest in planned:
                item = Item(src, dest, track, "conflict", matched, "another file already has that name")
            else:
                item = Item(src, dest, track, "move", matched)
                planned.add(dest)
            if apply:
                _apply(item, tagger, s, covers, matched, library, moved, in_folder="/" in rel)
            items.append(item)
            if on_item:
                on_item(item)
    finally:
        if apply and moved:
            _fix_playlists(root, moved)
            _fix_playlists(s.output_dir, moved)
            _remove_empty_dirs(root, {p.parent for p in moved})
        if library:
            library.close()
    return items


def _apply(item: Item, tagger: Downloader, s: Settings, covers: bool, matched: bool,
           library: Library | None, moved: dict[Path, Path], in_folder: bool) -> None:
    src = item.src
    try:
        if src.suffix.lower() in TAGGABLE and (matched or covers):
            cover = tagger.covers.get(item.track) if covers else None
            if matched:
                tag(src, item.track, cover if s.embed_cover else None, source=False)
            elif cover and s.embed_cover and not has_cover(src):
                tag(src, item.track, cover, source=False)
        if item.status == "move":
            item.dest.parent.mkdir(parents=True, exist_ok=True)
            src.rename(item.dest)
            moved[src.resolve()] = item.dest.resolve()
            if library:
                library.move(src, item.dest)
        if covers and s.save_cover:
            cover = tagger.covers.get(item.track)
            if cover:
                save_cover_file(item.dest, cover, in_folder)
    except OSError as exc:
        item.status, item.note = "error", str(exc)


def has_cover(path: Path) -> bool:
    try:
        audio = mutagen.File(path)
    except Exception:
        return False
    if audio is None or audio.tags is None:
        return False
    ext = path.suffix.lower()
    if ext == ".mp3":
        return bool(audio.tags.getall("APIC"))
    if ext == ".m4a":
        return "covr" in audio.tags
    if ext == ".flac":
        return bool(audio.pictures)
    return "metadata_block_picture" in audio.tags


def _fix_playlists(root: Path, moved: dict[Path, Path]) -> None:
    folder = root / "Playlists"
    if not folder.is_dir():
        return
    for m3u in list(folder.glob("*.m3u8")) + list(folder.glob("*.m3u")):
        lines = m3u.read_text(encoding="utf-8", errors="replace").splitlines()
        changed = False
        for i, line in enumerate(lines):
            if not line or line.startswith("#"):
                continue
            old = (m3u.parent / line).resolve() if not os.path.isabs(line) else Path(line).resolve()
            new = moved.get(old)
            if new:
                try:
                    lines[i] = os.path.relpath(new, m3u.parent.resolve()).replace(os.sep, "/")
                except ValueError:
                    lines[i] = str(new)
                changed = True
        if changed:
            m3u.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _remove_empty_dirs(root: Path, dirs: set[Path]) -> None:
    for d in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
        d = d.resolve()
        while d != root and root in d.parents:
            try:
                d.rmdir()  # only succeeds when empty
            except OSError:
                break
            d = d.parent
