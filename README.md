<p align="center">
  <img src="docs/assets/logo.svg" alt="tunevault logo" width="128" height="128">
</p>

<h1 align="center">tunevault</h1>

<p align="center">
  <b>Spotify, YouTube and YouTube Music downloader for your whole library.</b><br>
  Playlists, liked songs, saved albums and listening history as tagged MP3, M4A, Opus or FLAC files.
</p>

<p align="center">
  <a href="https://github.com/f00d4tehg0dz/tunevault/actions/workflows/ci.yml"><img src="https://github.com/f00d4tehg0dz/tunevault/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/f00d4tehg0dz/tunevault/releases"><img src="https://img.shields.io/github/v/release/f00d4tehg0dz/tunevault?sort=semver" alt="Latest release"></a>
  <a href="https://github.com/f00d4tehg0dz/tunevault/pkgs/container/tunevault"><img src="https://img.shields.io/badge/docker-ghcr.io-2496ED?logo=docker&logoColor=white" alt="Docker image"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

tunevault downloads your music from Spotify, YouTube and YouTube Music:
playlists, liked songs, saved albums and listening history. Use it from the
command line, from a web dashboard, or in Docker.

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

## Features

- **Spotify:** playlists, albums, artists, Liked Songs, followed playlists and saved albums
- **YouTube Music:** playlists, liked songs, library songs and albums, listening history
- **YouTube:** playlists, liked videos, Watch Later and watch history (music only by default)
- **Google Takeout:** your full YouTube watch history from a Takeout export
- **Good matches:** each song is matched on YouTube Music by title, artist and length
- **Clean files:** MP3, M4A, Opus or FLAC with tags, cover art and `.m3u8` playlists
- **MusicBrainz (optional):** album artist, original year, track numbers, genre and Cover Art Archive covers
- **Naming presets:** flat, `Artist/Album/01 Title`, Plex style, or your own template
- **Organize:** rename and retag a music folder you already have
- **Incremental sync:** re-running only downloads what's new
- **Web dashboard and Docker image** for running it on a home server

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

## Docker

The image includes ffmpeg and Deno. Music goes to `/music`; settings, cookies
and tokens go to `/config`.

```powershell
docker run -d --name tunevault -p 127.0.0.1:8800:8800 -v ${PWD}/music:/music -v ${PWD}/config:/config ghcr.io/f00d4tehg0dz/tunevault:latest
```

Then open <http://localhost:8800>, or use [docker-compose.yml](docker-compose.yml)
with `docker compose up -d`. CLI commands work too:

```powershell
docker run --rm -v ${PWD}/music:/music -v ${PWD}/config:/config ghcr.io/f00d4tehg0dz/tunevault get https://open.spotify.com/playlist/3cEYpjA9oz9GiPac4AsH4n
```

Upload your cookies.txt from the dashboard's Settings tab, or put it in
`config/tunevault/cookies.txt` and set `cookies_file` in
`config/tunevault/config.toml`.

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
delay = 3                         # seconds between downloads, see "rate limited" below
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

CI runs the tests on Windows and Linux, builds the package and builds and
smoke tests the Docker image on every push and pull request.

### Releases

The version lives in `tunevault/__init__.py` and follows semantic versioning.
To release, open Actions, pick **Release**, click **Run workflow** and choose
`patch`, `minor` or `major` (or type a version). The workflow bumps the
version, commits, tags `vX.Y.Z`, and publishes:

- a GitHub release with notes and the wheel and sdist attached
- a Docker image at `ghcr.io/f00d4tehg0dz/tunevault` tagged `X.Y.Z`, `X.Y` and `latest` (amd64 and arm64)
- a PyPI upload, once the `PUBLISH_TO_PYPI` repository variable is `true` and
  PyPI trusted publishing is set up for this repo

Pushing a `vX.Y.Z` tag by hand does the same, minus the bump.

The code lives in `tunevault/`: `sources/` reads each service, `matching.py`
picks the YouTube Music version of a song, `download.py` runs yt-dlp and writes
tags, `engine.py` ties it together and `web/` is the dashboard.

## FAQ

### How do I download a Spotify playlist as MP3?

Install tunevault and run `tunevault get <playlist link>`. Each song is found
on YouTube Music and saved as a tagged MP3 with cover art. Add `-f flac`,
`-f m4a` or `-f opus` for other formats.

### How do I download my Spotify Liked Songs?

Export a cookies.txt from a browser signed in to open.spotify.com (the
[setup guide](docs/setup.md#cookies) shows how), then run
`tunevault get spotify:liked --cookies cookies.txt`. You don't need a Spotify
developer app.

### How do I download my YouTube Music library or liked songs?

With a cookies.txt from a browser signed in to youtube.com, run
`tunevault get ytm:liked ytm:playlists ytm:songs ytm:albums`.

### Can it download my YouTube or YouTube Music history?

Yes. `ytm:history` reads recent YouTube Music listening history and
`yt:history` reads YouTube watch history, keeping only music unless you pass
`--all-videos`. For your full history, import a Google Takeout
`watch-history.json` with `takeout:PATH`.

### Does it download the music video or the song?

The song. Spotify tracks are matched to the official YouTube Music audio, and
music videos from YouTube are swapped for the album version when one exists.

### Is it a spotDL alternative?

Yes. It covers what spotDL does for Spotify, adds YouTube and YouTube Music
libraries and history, keeps working with Spotify's 2026 API limits by using
your browser session, and recognises existing `Artist - Title.mp3` files so it
won't download them again.

### YouTube says the session has been rate limited. What now?

YouTube slows down signed-in sessions that download too fast, and then every
request fails for up to an hour. tunevault waits `delay` seconds (3 by default)
between downloads to avoid it. If it happens anyway, the whole run pauses
(10 minutes, doubling each time), slows down, and carries on by itself. After
4 pauses it stops and saves what's left for later instead of marking it all
failed. Run `tunevault retry` when you're ready, or press **Retry now** on the
dashboard's Library tab. For a big first sync, `--delay 6` or more and
`-t 2` help.

### What happens when a video is private or removed?

tunevault tries the next best match on YouTube Music. Only when nothing else
fits does the song count as failed, and it goes on the retry list.

### Can I run it on a server or NAS?

Yes. Use the Docker image and open the dashboard in a browser. See
[Docker](#docker).

## Notes

- Playlists made by Spotify itself (links containing `37i9dQZF`) are often
  blocked for outside tools. Copy the songs into your own playlist.
- Songs that weren't found or failed are listed in
  `<music folder>/.tunevault/failed.txt` and on the dashboard's Library tab.
  The ones that failed stay on a retry list: `tunevault retry` downloads them,
  `tunevault retry --list` shows them and `--clear` empties it.
- Only download music you have the right to keep.

This project replaces my old spotDL-based spotify-downloader.

## License

MIT
