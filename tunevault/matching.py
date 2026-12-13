"""Find the YouTube Music version of a track.

Spotify tracks have no video; plain YouTube uploads are often music videos with
intros, skits or talking. Both are searched on YouTube Music and scored on
title, artist and duration. "Song" results (official label audio) are tried
first, then videos.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz import fuzz

from tunevault.models import Track, normalize
from tunevault.sources.ytmusic import YTMusicSource

ACCEPT = 72.0  # minimum score (0-100) to accept a match

_VERSION = re.compile(
    r"\s+-\s+(?:(?:\d{4}\s+)?remaster(?:ed)?.*|.*\bversion\b.*|from\s.*|live.*|radio edit|"
    r"single.*|mono|stereo|acoustic|demo)$",
    re.IGNORECASE,
)
_PAREN_FEAT = re.compile(r"\s*[\(\[](?:feat|ft|with)\.?\s[^\)\]]*[\)\]]", re.IGNORECASE)
# Words that change which recording it is; a mismatch here costs points.
_MARKERS = ("live", "remix", "acoustic", "instrumental", "karaoke", "cover", "slowed",
            "sped up", "nightcore", "8d", "reverb", "demo")


@dataclass
class Match:
    track: Track
    score: float


def base_title(title: str) -> str:
    return _PAREN_FEAT.sub("", _VERSION.sub("", title)).strip()


def score(want: Track, cand: Track) -> float:
    t_full = fuzz.token_set_ratio(normalize(want.title), normalize(cand.title))
    t_base = fuzz.token_set_ratio(normalize(base_title(want.title)),
                                  normalize(base_title(cand.title)))
    title_s = max(t_full, t_base)

    if want.artists and cand.artists:
        artist_s = max(
            fuzz.token_set_ratio(normalize(a), normalize(b))
            for a in want.artists for b in cand.artists
        )
    elif want.artists:
        # Candidate has no artist field: look for the artist in its title instead.
        artist_s = fuzz.partial_ratio(normalize(want.artists[0]), normalize(cand.title))
    else:
        artist_s = 60.0

    s = 0.6 * title_s + 0.4 * artist_s

    if want.duration and cand.duration:
        diff = abs(want.duration - cand.duration)
        if diff > 60:
            s -= 40
        elif diff > 20:
            s -= 15
        elif diff <= 5:
            s += 5

    want_l, cand_l = want.title.lower(), cand.title.lower()
    for marker in _MARKERS:
        if (marker in cand_l) != (marker in want_l):
            s -= 12
    if cand.loose_video:
        s -= 3  # prefer the clean audio track when scores are close
    return max(0.0, min(100.0, s))


class Matcher:
    def __init__(self, ytmusic: YTMusicSource):
        self.ytmusic = ytmusic

    def candidates(self, want: Track, thorough: bool = False) -> list[Match]:
        """Every acceptable match, best first. Songs are searched first; videos
        only when no song is a confident match, or always when thorough."""
        artist = want.artists[0] if want.artists else ""
        query = f"{artist} {base_title(want.title)}".strip()
        found: dict[str, Match] = {}
        for search in (self.ytmusic.search_songs, self.ytmusic.search_videos):
            try:
                results = search(query)
            except Exception:
                continue
            for cand in results:
                if not cand.video_id:
                    continue
                m = Match(cand, score(want, cand))
                if cand.video_id not in found or m.score > found[cand.video_id].score:
                    found[cand.video_id] = m
            best = max((m.score for m in found.values()), default=0)
            if not thorough and best >= ACCEPT + 10:
                break  # a confident song match; no need to look at videos
        ranked = sorted(found.values(), key=lambda m: m.score, reverse=True)
        return [m for m in ranked if m.score >= ACCEPT]

    def find(self, want: Track) -> Match | None:
        ranked = self.candidates(want)
        return ranked[0] if ranked else None
