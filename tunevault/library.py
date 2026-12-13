"""What is already on disk: a small SQLite archive plus a scan of existing files.

The archive remembers every track tunevault has fetched (keyed by service and
ID), so re-running a sync only downloads new songs. The file scan means songs
you already had, e.g. from an older downloader using "Artist - Title" names,
are not fetched again.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path

from tunevault.models import Track, normalize

AUDIO_EXT = {".mp3", ".m4a", ".opus", ".ogg", ".flac", ".wav", ".webm", ".aac"}

SCHEMA = """
create table if not exists downloads (
    key        text primary key,   -- origin:source_id
    fuzzy_key  text not null,
    video_id   text,
    path       text not null,
    title      text,
    artist     text,
    added_at   real not null
);
create index if not exists downloads_fuzzy on downloads(fuzzy_key);
"""


class Library:
    def __init__(self, root: Path, archive_path: Path):
        self.root = root
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(archive_path, check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._lock = threading.Lock()
        self._on_disk: dict[str, Path] | None = None

    # ------------------------------------------------------------- file scan
    def _scan(self) -> dict[str, Path]:
        if self._on_disk is None:
            found: dict[str, Path] = {}
            if self.root.exists():
                for p in self.root.rglob("*"):
                    if p.suffix.lower() in AUDIO_EXT and p.is_file():
                        found.setdefault(normalize(p.stem), p)
            self._on_disk = found
        return self._on_disk

    # ---------------------------------------------------------------- lookup
    def existing(self, track: Track) -> Path | None:
        """Path of a file that already holds this song, if any."""
        with self._lock:
            row = self._db.execute(
                "select path from downloads where key = ? or fuzzy_key = ? limit 1",
                (track.key, track.fuzzy_key),
            ).fetchone()
        if row and Path(row[0]).exists():
            return Path(row[0])
        on_disk = self._scan()
        for name in (f"{track.artist} - {track.title}", f"{track.artists[0] if track.artists else ''} - {track.title}"):
            hit = on_disk.get(normalize(name))
            if hit and hit.exists():
                return hit
        return None

    def record(self, track: Track, path: Path) -> None:
        with self._lock:
            self._db.execute(
                "insert or replace into downloads values (?,?,?,?,?,?,?)",
                (track.key, track.fuzzy_key, track.video_id, str(path), track.title,
                 track.artist, time.time()),
            )
            self._db.commit()
        if self._on_disk is not None:
            self._on_disk.setdefault(normalize(path.stem), path)

    def move(self, old: Path, new: Path) -> None:
        """Point archive rows at a file's new location after it was renamed."""
        with self._lock:
            self._db.execute("update downloads set path = ? where path in (?, ?)",
                             (str(new), str(old), str(old.resolve())))
            self._db.commit()
        self._on_disk = None

    def rows(self, query: str = "", limit: int = 500) -> list[dict]:
        sql = "select key, video_id, path, title, artist, added_at from downloads"
        args: tuple = ()
        if query:
            sql += " where title like ? or artist like ?"
            args = (f"%{query}%", f"%{query}%")
        sql += " order by added_at desc limit ?"
        with self._lock:
            cur = self._db.execute(sql, (*args, limit))
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]

    def count(self) -> int:
        with self._lock:
            return self._db.execute("select count(*) from downloads").fetchone()[0]

    def close(self) -> None:
        self._db.close()


def write_m3u(path: Path, files: list[Path]) -> None:
    """Extended M3U with paths relative to the playlist file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["#EXTM3U"]
    for f in files:
        try:
            rel = os.path.relpath(f.resolve(), path.parent.resolve())
        except ValueError:  # different drive on Windows
            rel = str(f.resolve())
        lines.append(rel.replace(os.sep, "/"))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
