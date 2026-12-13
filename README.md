# tunevault

Download your music from Spotify, YouTube and YouTube Music: playlists, liked
songs, saved albums and listening history. Use it from the command line or
from a web dashboard.

Every song comes from YouTube Music. Spotify tracks are matched to the same
song on YouTube Music by title, artist and length, and music videos from plain
YouTube are swapped for the clean album audio when there is one. Files are
tagged with title, artists, album, track number, year and cover art, and each
playlist gets an `.m3u8` file you can open in any player.

Optionally it can look every song up on MusicBrainz for proper tags (album
artist, original year, track numbers, genre) and album covers, name files with
folder layouts like `Artist/Album (Year)/01 - Title`, and clean up a music
folder you already have.

**New here? Follow the [setup guide](docs/setup.md).**

## Install

You need Python 3.11+, [ffmpeg](https://ffmpeg.org/) and
[Deno](https://deno.com/) or Node.js.

```powershell
winget install Gyan.FFmpeg
winget install DenoLand.Deno
winget install astral-sh.uv
uv tool install git+https://github.com/f00d4tehg0dz/tunevault
tunevault doctor
```

## Use it

```powershell
# Public links need no sign-in
tunevault get https://open.spotify.com/playlist/3cEYpjA9oz9GiPac4AsH4n
tunevault get "https://music.youtube.com/playlist?list=..."
tunevault get "https://www.youtube.com/playlist?list=..."

# See what's in something before downloading it
tunevault list spotify:liked
tunevault get --dry-run yt:history

# Your own libraries (needs cookies, see the setup guide)
tunevault get spotify:liked spotify:playlists ytm:liked ytm:playlists yt:playlists

# Everything listed under `sync` in your config
tunevault sync

# Album folders with MusicBrainz tags and a cover.jpg in each folder
tunevault get spotify:liked --naming plex --musicbrainz --save-cover

# Rename and retag music you already have (shows the plan; add --apply to do it)
tunevault organize "D:\Music" --naming artist-album --musicbrainz --covers

# The web dashboard
tunevault web
```

Running the same thing again only downloads what's new. tunevault keeps a small
database in `<music folder>/.tunevault/` and also spots existing
`Artist - Title.mp3` files, so a folder from spotDL or another tool won't be
downloaded twice.

## Web dashboard

`tunevault web` opens a dashboard at <http://127.0.0.1:8800> that does
everything the CLI does:

- paste links or tick your Spotify, YouTube Music and YouTube libraries
- preview every track first, or do a dry run
- watch downloads live and cancel them
- browse and play what you've downloaded, and see what wasn't found
- rename and retag an existing music folder, with a preview first
- edit settings, upload your cookies and manage the sync list

It only listens on your own computer unless you pass `--host`.

## Targets

| Target | Reads | Needs |
| --- | --- | --- |
| Spotify track, album, playlist or artist link | that item | nothing |
| `spotify:liked` | Liked Songs | Spotify cookie or API |
| `spotify:playlists` | every playlist in your library, including followed ones | Spotify cookie or API |
| `spotify:albums` | saved albums | Spotify cookie or API |
| YouTube Music song, album or playlist link | that item | nothing |
| `ytm:liked` | liked songs | YouTube cookie |
| `ytm:playlists` | your playlists | YouTube cookie |
| `ytm:songs`, `ytm:albums` | songs and albums saved to your library | YouTube cookie |
| `ytm:history` | listening history | YouTube cookie |
| YouTube video or playlist link | that item | nothing |
| `yt:liked`, `yt:watchlater`, `yt:playlists` | your lists | YouTube cookie |
| `yt:history` | watch history, songs only | YouTube cookie |
| `takeout:PATH` | a Google Takeout `watch-history.json` | the file |

History reads the newest 200 entries unless you change `--history-limit`.

## Signing in

There's no public API for YouTube watch history or your YouTube Music library,
and Spotify's API stopped returning the tracks of playlists you don't own in
2026. So tunevault signs in with cookies exported from your browser. One
cookies.txt with your youtube.com and spotify.com cookies covers every source.

Export only those two sites, not your whole browser, and keep the file private.
The [setup guide](docs/setup.md#cookies) has the steps. Google Takeout and the
official Spotify API are covered there too.

## Naming, tags and covers

`filename` (or `--naming`) takes a preset or your own template. A `/` makes a
folder.

| Preset | Example |
| --- | --- |
| `flat` (default) | `The White Stripes - Seven Nation Army.mp3` |
| `artist-album` | `The White Stripes/Elephant/01 Seven Nation Army.mp3` |
| `artist-year-album` | `The White Stripes/2003 - Elephant/01 Seven Nation Army.mp3` |
| `plex` | `The White Stripes/Elephant (2003)/01 - Seven Nation Army.mp3` |

Fields for your own template: `{artist}` `{album_artist}` `{title}` `{album}`
`{year}` `{track}` `{disc}` `{genre}` `{playlist}`. Parts with nothing in them
are dropped, and a song with no album goes in a `Singles` folder.

With `musicbrainz = true` (or `--musicbrainz`) each song is looked up on
[MusicBrainz](https://musicbrainz.org/) and gets its album artist, original
release year, track and disc numbers, genre and MusicBrainz IDs, plus the cover
from the [Cover Art Archive](https://coverartarchive.org/). Songs from Spotify
keep Spotify's titles and only have gaps filled; songs from YouTube take the
MusicBrainz version. MusicBrainz allows about one lookup a second, so this makes
big first syncs slower.

Covers are embedded by default (`embed_cover`). `save_cover = true` (or
`--save-cover`) also writes `cover.jpg` into each album folder, or `Song.jpg`
next to the song in a flat folder.

`tunevault organize [folder]` applies all of this to files already on disk,
including music tunevault didn't download. It reads each file's tags (or the
`Artist - Title` file name), optionally fixes them from MusicBrainz, and moves
the file to where your naming says. It only prints the plan unless you add
`--apply`, it never overwrites a file, and playlists in `Playlists/` are updated
to follow the moves. The dashboard has the same thing under Organize.

## Configuration

`tunevault init` writes a commented `tunevault.toml`. tunevault reads
`./tunevault.toml` first, then `%APPDATA%\tunevault\config.toml` on Windows or
`~/.config/tunevault/config.toml` elsewhere. Command line flags override it.

```toml
output_dir = "~/Music/tunevault"
filename = "plex"                 # or flat, artist-album, artist-year-album, or a template
format = "mp3"                    # mp3, m4a, opus or flac
bitrate = "192k"
threads = 4
musicbrainz = true                # clean tags and covers from MusicBrainz
embed_cover = true
save_cover = false                # also write cover.jpg into album folders
cookies_file = "~/tunevault-cookies.txt"

sync = ["spotify:liked", "spotify:playlists", "ytm:liked", "ytm:playlists", "yt:playlists"]

[history]
limit = 200
music_only = true
```

## Development

```powershell
uv venv
uv pip install -e ".[dev]"
.venv\Scripts\pytest
.venv\Scripts\ruff check .
```

The code lives in `tunevault/`: `sources/` reads each service, `matching.py`
picks the YouTube Music version of a song, `download.py` runs yt-dlp and writes
tags, `engine.py` ties it together and `web/` is the dashboard.

## Notes

- Playlists made by Spotify itself (links containing `37i9dQZF`) are often
  blocked for outside tools. Copy the songs into your own playlist.
- Songs that weren't found or failed are listed in
  `<music folder>/.tunevault/failed.txt` and on the dashboard's Library tab.
- Only download music you have the right to keep.

This project replaces my old spotDL-based spotify-downloader.

## License

MIT
