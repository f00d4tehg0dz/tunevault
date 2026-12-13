# Setup guide

This walks through a full setup on Windows. macOS and Linux work the same way,
just swap the install commands for your package manager.

1. [Install the tools](#1-install-the-tools)
2. [Install tunevault](#2-install-tunevault)
3. [Try a public playlist](#3-try-a-public-playlist)
4. [Sign in with cookies](#cookies)
5. [Pick what to back up](#5-pick-what-to-back-up)
6. [Use the web dashboard](#6-use-the-web-dashboard)
7. [Full watch history from Google Takeout](#7-full-watch-history-from-google-takeout)
8. [Optional: official Spotify API](#8-optional-official-spotify-api)
9. [Keep it in sync automatically](#9-keep-it-in-sync-automatically)
10. [Troubleshooting](#troubleshooting)

## 1. Install the tools

tunevault needs Python 3.11 or newer, ffmpeg (to convert audio) and a
JavaScript runtime (yt-dlp uses it to talk to YouTube).

```powershell
winget install Python.Python.3.13
winget install Gyan.FFmpeg
winget install DenoLand.Deno
winget install astral-sh.uv
```

Close and reopen your terminal afterwards so the new commands are on PATH.
Node.js works instead of Deno if you already have it.

## 2. Install tunevault

```powershell
uv tool install git+https://github.com/f00d4tehg0dz/tunevault
```

Check everything is found:

```powershell
tunevault doctor
```

You should see paths for ffmpeg and a JavaScript runtime. "cookies: none" is
fine for now.

To work on the code instead, clone the repo and run `uv venv` then
`uv pip install -e ".[dev]"` inside it.

## 3. Try a public playlist

Anything public works without signing in:

```powershell
tunevault list https://open.spotify.com/playlist/3cEYpjA9oz9GiPac4AsH4n
tunevault get https://open.spotify.com/playlist/3cEYpjA9oz9GiPac4AsH4n
```

Files go to `Music\tunevault` in your user folder unless you set `output_dir`.
A `Playlists` folder next to them gets an `.m3u8` file per playlist that any
music player can open.

If you already have a folder of `Artist - Title.mp3` files (for example from
spotDL), point `output_dir` at it and tunevault will skip those songs.

## Cookies

Your liked songs, private playlists and listening history aren't available from
any public API, so tunevault reads them the same way your browser does: with
your browser's sign-in cookies.

1. Sign in to <https://www.youtube.com> and, for Spotify, <https://open.spotify.com>
   in Chrome, Edge or Firefox.
2. Install a cookies.txt exporter, for example "Get cookies.txt LOCALLY"
   ([Chrome](https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc),
   [Firefox](https://addons.mozilla.org/firefox/addon/get-cookies-txt-locally/)).
3. Open youtube.com, click the extension and export. Do the same on
   open.spotify.com. Export each site on its own rather than "all cookies":
   a full export holds the sign-ins for every site you use, including your
   email and bank.
4. Put both exports into one file. Simply paste the Spotify lines under the
   YouTube ones, keeping the `# Netscape HTTP Cookie File` line at the top.
5. Either upload the file in the dashboard (Settings, Sign-in), which keeps only
   the YouTube, Google and Spotify lines and stores it in your config folder,
   or set the path in your config:

   ```toml
   cookies_file = "C:/Users/you/tunevault-cookies.txt"
   ```

Run `tunevault doctor` again. It should say "YouTube / YouTube Music sign-in:
yes" and "Spotify sign-in (sp_dc): yes".

Treat this file like a password. Anyone who has it can act as you on those
sites until you sign out. Signing out of YouTube or Spotify in that browser
makes the cookies stop working, so you'll need to export again after that.

For YouTube only, you can skip the file and let yt-dlp read Firefox directly:
`cookies_from_browser = "firefox"`. This doesn't cover YouTube Music library
pages or Spotify, and Chrome and Edge usually block it on Windows.

## 5. Pick what to back up

Preview a target first with `tunevault list`, then download with
`tunevault get`:

```powershell
tunevault list spotify:liked
tunevault get spotify:liked spotify:playlists spotify:albums
tunevault get ytm:liked ytm:playlists ytm:songs
tunevault get yt:playlists yt:liked
tunevault get --dry-run yt:history
```

All the targets are listed in the [README](../README.md#targets).

History targets read the newest 200 entries by default. Change it with
`--history-limit 1000` or `history.limit` in the config. YouTube watch history
is filtered down to songs and music videos, so your tutorials and vlogs are
skipped. Add `--all-videos` to keep everything.

When a song comes from plain YouTube (a music video, a lyric video) tunevault
looks for the same song on YouTube Music and downloads that clean audio
instead. Pass `--keep-video-audio` to rip the video's own audio.

## 6. Use the web dashboard

```powershell
tunevault web
```

This opens <http://127.0.0.1:8800> in your browser. From there you can:

- paste links or tick your libraries and download them, with a dry run and a
  preview of every track first
- watch jobs run live and cancel them
- browse and play what you've downloaded, and see what failed
- rename and retag a music folder under Organize (preview first, then apply)
- change every setting, upload your cookies and edit the saved sync list

The dashboard only listens on your own computer. To open it from your phone on
the same network, run `tunevault web --host 0.0.0.0 --allow-host 192.168.1.20`
using your PC's LAN address. There's no login, so only do that on a network
you trust.

## 7. Tidy names, tags and covers

By default files land in one folder as `Artist - Title.mp3`. To get album
folders, proper tags from MusicBrainz and a `cover.jpg` in each folder, add this
to your `tunevault.toml` (or tick the same options in the dashboard Settings):

```toml
filename = "plex"     # Artist/Album (Year)/01 - Title
musicbrainz = true
save_cover = true
```

The other presets are `flat`, `artist-album` and `artist-year-album`. The README
lists the fields for writing your own.

To tidy music you already have, preview first:

```powershell
tunevault organize "D:\Music" --naming plex --musicbrainz --covers
```

Check the list it prints, then run the same command with `--apply`. Files are
only moved, never overwritten, and a file whose new name is taken is left
where it is.

## 8. Full watch history from Google Takeout

The live history feeds only go back a limited way. For everything:

1. Go to <https://takeout.google.com>, click "Deselect all", then tick
   "YouTube and YouTube Music".
2. Click "All YouTube data included", deselect everything except "history".
3. Click "Multiple formats" and set history to JSON.
4. Export, download the zip and unzip it.
5. Run:

   ```powershell
   tunevault get "takeout:C:\Users\you\Downloads\Takeout\YouTube and YouTube Music\history\watch-history.json" --history-limit 0
   ```

`--history-limit 0` means no limit. Songs played in YouTube Music are kept as
they are; plain YouTube entries go through the same music filter as above.

## 9. Optional: official Spotify API

The Spotify cookie is enough for everything. If you'd rather use Spotify's own
API for your library (it needs Premium):

1. Go to <https://developer.spotify.com/dashboard> and create an app.
2. Add the redirect URI `http://127.0.0.1:8898/callback` and tick "Web API".
3. Copy the client ID (and secret) into your config:

   ```toml
   [spotify]
   client_id = "..."
   client_secret = "..."
   ```

4. Run `tunevault auth spotify` once and approve the request in your browser.

Since February 2026, Spotify only lets these apps read the tracks of playlists
you own. tunevault reads playlists you follow through the web player instead,
so you don't lose anything.

## 10. Keep it in sync automatically

Create a config with the things you want backed up:

```powershell
tunevault init
notepad tunevault.toml
```

```toml
sync = ["spotify:liked", "spotify:playlists", "ytm:liked", "ytm:playlists", "yt:playlists"]
```

Move the file to `%APPDATA%\tunevault\config.toml` so it's used from any
folder, then test it with `tunevault sync`.

To run it every night, open Task Scheduler, choose "Create Basic Task", pick a
daily trigger and set the action to start the program `tunevault` with the
argument `sync`. Only new songs are downloaded on each run.

## Troubleshooting

**"ffmpeg was not found"**: install it (step 1) and open a new terminal.

**"Sign in to confirm you're not a bot"** or most downloads failing: export
fresh cookies, and make sure Deno or Node is installed. Updating yt-dlp often
helps too: `uv tool upgrade tunevault`.

**"The current session has been rate-limited by YouTube"**: you downloaded
too much too fast. tunevault pauses and carries on by itself, and whatever is
left after a few pauses goes on the retry list. Run `tunevault retry` an hour
or so later. For big libraries, slow down: `tunevault sync --delay 6 -t 2`, or
set `delay = 6` in the config (Settings on the dashboard).

**A Spotify playlist hangs or says it's unavailable**: playlists made by
Spotify itself (their links contain `37i9dQZF`, like "Today's Top Hits") are
often blocked for outside tools. Copy the songs into a playlist of your own.
Private playlists need the Spotify cookie.

**A song matched the wrong version**: check `.tunevault/failed.txt` in your
music folder for songs that weren't found. For a wrong match, delete the file
and download that song by its YouTube Music link instead.

**YouTube Music library or history returns nothing**: your cookies are
probably for a different Google account than the one you use YouTube Music
with, or they've expired. Export them again from the right account.
