"""Command line interface."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from rich.console import Console
from rich.table import Table

from tunevault import __version__
from tunevault import config as cfg
from tunevault.config import Settings

console = Console(highlight=False)

TARGET_HELP = """\
targets:
  Links       Spotify track/album/playlist/artist, YouTube video/playlist,
              YouTube Music song/playlist/album
  spotify:liked      Spotify Liked Songs           (sp_dc cookie or official API)
  spotify:playlists  every playlist in your Spotify library
  spotify:albums     albums saved in your Spotify library
  ytm:liked          YouTube Music liked songs     (youtube.com cookies)
  ytm:playlists      your YouTube Music playlists
  ytm:songs          songs saved to your YouTube Music library
  ytm:albums         albums saved to your YouTube Music library
  ytm:history        YouTube Music listening history (recent)
  yt:liked           YouTube liked videos
  yt:watchlater      YouTube Watch Later
  yt:playlists       your YouTube playlists
  yt:history         YouTube watch history, music only by default
  takeout:PATH       Google Takeout watch-history.json (full history)
"""


def _settings(args) -> tuple[Settings, Path | None]:
    settings, path = cfg.load(getattr(args, "config", None))
    for name in ("output_dir", "cookies_file"):
        value = getattr(args, name, None)
        if value is not None:
            setattr(settings, name, Path(value).expanduser().resolve())
    for name in ("format", "threads", "cookies_from_browser", "bitrate", "delay"):
        value = getattr(args, name, None)
        if value is not None:
            setattr(settings, name, value)
    if getattr(args, "history_limit", None) is not None:
        settings.history_limit = args.history_limit
    if getattr(args, "all_videos", False):
        settings.history_music_only = False
    if getattr(args, "keep_video_audio", False):
        settings.prefer_ytmusic_audio = False
    if getattr(args, "playlist_folders", False):
        settings.playlist_folders = True
    if getattr(args, "naming", None):
        settings.filename = args.naming
    if getattr(args, "musicbrainz", None) is not None:
        settings.musicbrainz = args.musicbrainz
    if getattr(args, "save_cover", False):
        settings.save_cover = True
    if getattr(args, "no_embed_cover", False):
        settings.embed_cover = False
    cfg.validate(settings)
    return settings, path


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("-o", "--output-dir", dest="output_dir", help="where to save files")
    p.add_argument("-f", "--format", choices=cfg.AUDIO_FORMATS)
    p.add_argument("-b", "--bitrate", help="e.g. 192k, 320k")
    p.add_argument("-t", "--threads", type=int)
    p.add_argument("--delay", type=float, metavar="SECONDS",
                   help="seconds between YouTube downloads (default 3). YouTube rate limits "
                        "sessions that go too fast; raise this for big libraries")
    p.add_argument("--cookies", dest="cookies_file", help="Netscape cookies.txt")
    p.add_argument("--cookies-from-browser", dest="cookies_from_browser",
                   help="read YouTube cookies from a browser, e.g. firefox")
    p.add_argument("--history-limit", type=int, help="how many history entries to read")
    p.add_argument("--all-videos", action="store_true",
                   help="keep non-music videos from watch history")
    p.add_argument("--keep-video-audio", action="store_true",
                   help="for YouTube videos, download the video's own audio instead of "
                        "the matching YouTube Music track")
    p.add_argument("--playlist-folders", action="store_true",
                   help="one sub-folder per playlist")
    _add_tagging(p)


def _add_tagging(p: argparse.ArgumentParser) -> None:
    p.add_argument("--naming", metavar="TEMPLATE",
                   help="file naming: a preset (flat, artist-album, artist-year-album, plex) "
                        "or a template like '{album_artist}/{album}/{track} {title}'")
    p.add_argument("--musicbrainz", action=argparse.BooleanOptionalAction, default=None,
                   help="look songs up on MusicBrainz for clean tags and covers")
    p.add_argument("--save-cover", action="store_true",
                   help="also save cover.jpg next to the music")
    p.add_argument("--no-embed-cover", action="store_true", help="don't embed cover art in files")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="tunevault",
        description="Back up Spotify, YouTube and YouTube Music playlists, likes and "
                    "history as local audio files.",
        epilog=TARGET_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"tunevault {__version__}")
    p.add_argument("-c", "--config", type=Path, help="config file (default: tunevault.toml)")
    sub = p.add_subparsers(dest="command", required=True)

    g = sub.add_parser("get", help="download targets", epilog=TARGET_HELP,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    g.add_argument("targets", nargs="+")
    g.add_argument("-n", "--dry-run", action="store_true", help="match only, download nothing")
    _add_common(g)

    ls = sub.add_parser("list", help="show what a target contains", epilog=TARGET_HELP,
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    ls.add_argument("targets", nargs="+")
    _add_common(ls)

    s = sub.add_parser("sync", help="download everything listed under `sync` in the config")
    s.add_argument("-n", "--dry-run", action="store_true")
    _add_common(s)

    r = sub.add_parser(
        "retry", help="try again the songs that failed or were put off by a rate limit",
        description="Earlier runs keep a list of songs that failed or were left over when "
                    "YouTube rate limited the session. This downloads them again.")
    r.add_argument("--list", action="store_true", help="show the list, download nothing")
    r.add_argument("--clear", action="store_true", help="empty the list")
    _add_common(r)

    a = sub.add_parser("auth", help="sign in to the official Spotify API (optional)")
    a.add_argument("service", choices=["spotify"])

    sub.add_parser("doctor", help="check ffmpeg, cookies and sign-ins")

    w = sub.add_parser("web", help="open the web dashboard")
    w.add_argument("--host", default="127.0.0.1",
                   help="address to listen on (default 127.0.0.1, this computer only)")
    w.add_argument("--port", type=int, default=8800)
    w.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                   help="extra hostname or IP the dashboard may be reached by, e.g. your LAN IP")
    w.add_argument("--no-browser", action="store_true", help="don't open a browser tab")

    o = sub.add_parser(
        "organize", help="rename, retag and add covers to music already on disk",
        description="Rename files to your naming template, optionally fixing tags and covers "
                    "from MusicBrainz. Shows the plan only, unless you pass --apply.")
    o.add_argument("folder", nargs="?", type=Path, help="music folder (default: output_dir)")
    o.add_argument("--apply", action="store_true", help="actually rename and retag")
    o.add_argument("--covers", action="store_true",
                   help="embed cover art from MusicBrainz into files that match")
    _add_tagging(o)

    i = sub.add_parser("init", help="write an example config file")
    i.add_argument("path", nargs="?", type=Path, default=Path("tunevault.toml"))
    return p


# --------------------------------------------------------------------- commands
def cmd_list(args) -> int:
    from tunevault.engine import Engine

    settings, _ = _settings(args)
    engine = Engine(settings)
    status = 0
    try:
        for target in args.targets:
            try:
                cols = engine.resolve(target)
            except Exception as exc:
                console.print(f"[red]{target}: {exc}[/]")
                status = 1
                continue
            for col in cols:
                table = Table(title=f"{col.name}  ({len(col.tracks)} tracks)", title_justify="left")
                table.add_column("#", justify="right", style="dim")
                table.add_column("Artist")
                table.add_column("Title")
                table.add_column("Album", style="dim")
                table.add_column("Len", justify="right", style="dim")
                for n, t in enumerate(col.tracks, 1):
                    length = f"{int(t.duration // 60)}:{int(t.duration % 60):02d}" if t.duration else ""
                    table.add_row(str(n), t.artist, t.title, t.album or "", length)
                console.print(table)
    finally:
        engine.close()
    return status


def cmd_get(args, targets: list[str] | None = None) -> int:
    from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn

    from tunevault.engine import Engine

    settings, _ = _settings(args)
    targets = targets or args.targets
    if not shutil.which("ffmpeg") and "ffmpeg_location" not in settings.yt_dlp_options:
        console.print("[red]ffmpeg was not found on PATH; install it (winget install ffmpeg).[/]")
        return 2
    engine = Engine(settings)
    dry = getattr(args, "dry_run", False)
    icons = {"downloaded": "[green]+[/]", "exists": "[dim]=[/]", "planned": "[cyan]>[/]",
             "no-match": "[yellow]?[/]", "failed": "[red]![/]", "cancelled": "[dim]-[/]",
             "deferred": "[yellow]~[/]"}
    console.print(f"Saving to [bold]{settings.output_dir}[/]" + ("  (dry run)" if dry else ""))
    with Progress(TextColumn("{task.description}"), BarColumn(), MofNCompleteColumn(),
                  console=console, transient=True) as progress:
        task = None

        def on_collection(col):
            nonlocal task
            if task is not None:
                progress.remove_task(task)
            console.print(f"\n[bold]{col.name}[/] [dim]({len(col.tracks)} tracks)[/]")
            task = progress.add_task(col.name[:40], total=len(col.tracks))

        def on_outcome(o):
            if o.status != "exists":
                extra = f" [dim]{o.detail}[/]" if o.detail and o.status != "planned" else ""
                progress.console.print(f"  {icons[o.status]} {o.track.display}{extra}")
            progress.advance(task)

        def on_notice(msg):
            progress.console.print(f"[yellow]{msg}[/]")

        try:
            report = engine.run(targets, dry_run=dry, on_collection=on_collection,
                                on_outcome=on_outcome, on_notice=on_notice)
        except KeyboardInterrupt:
            console.print("\n[yellow]Stopped.[/] Run the same command again to pick up where "
                          "it left off, or `tunevault retry` for the songs that failed.")
            return 130
        finally:
            engine.close()

    for err in report.errors:
        console.print(f"[red]error[/] {err}")
    parts = [f"{report.count('downloaded')} downloaded", f"{report.count('exists')} already had"]
    if dry:
        parts.append(f"{report.count('planned')} would download")
    parts += [f"{report.count('no-match')} not found", f"{report.count('failed')} failed"]
    if report.count("deferred"):
        parts.append(f"{report.count('deferred')} put off by the rate limit")
    console.print("\n" + ", ".join(parts))
    if not dry and (report.count("failed") or report.count("deferred")):
        console.print("Run [bold]tunevault retry[/] later to try those again.")
    if report.count("no-match") or report.count("failed"):
        console.print(f"[dim]Details: {settings.output_dir / '.tunevault' / 'failed.txt'}[/]")
    return 1 if report.errors or report.count("failed") else 0


def cmd_sync(args) -> int:
    settings, path = _settings(args)
    if not settings.sync:
        where = path or "tunevault.toml"
        console.print(f"Nothing to sync: add targets to `sync = [...]` in {where} "
                      "(run `tunevault init` for an example).")
        return 2
    return cmd_get(args, settings.sync)


def cmd_retry(args) -> int:
    from tunevault.library import Library

    settings, _ = _settings(args)
    if args.list or args.clear:
        lib = Library(settings.output_dir, settings.archive_path)
        try:
            items = lib.retry_items()
            if args.clear:
                lib.clear_retry_list()
                console.print(f"Cleared {len(items)} song(s) from the retry list.")
                return 0
            if not items:
                console.print("The retry list is empty.")
                return 0
            table = Table(title=f"Waiting for retry ({len(items)})", title_justify="left")
            table.add_column("Song")
            table.add_column("Playlist", style="dim")
            table.add_column("Tries", justify="right", style="dim")
            table.add_column("Last error", style="dim", overflow="fold")
            for track, playlist, info in items:
                table.add_row(track.display, playlist or "", str(info["tries"]),
                              (info["detail"] or info["status"])[:120])
            console.print(table)
        finally:
            lib.close()
        return 0
    return cmd_get(args, ["retry"])


def cmd_auth(args) -> int:
    from tunevault.engine import SPOTIFY_TOKEN
    from tunevault.sources.spotify import make_api_client

    settings, _ = _settings(args)
    if not settings.spotify_client_id:
        console.print(
            "Set [bold]client_id[/] (and optionally client_secret) under [spotify] in your "
            "config first. Create an app at https://developer.spotify.com/dashboard with "
            f"redirect URI {settings.spotify_redirect_uri}.")
        return 2
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    client = make_api_client(settings.spotify_client_id, settings.spotify_client_secret,
                             settings.spotify_redirect_uri,
                             settings.state_dir / SPOTIFY_TOKEN, interactive=True)
    me = client.current_user()
    console.print(f"Signed in to Spotify as [bold]{me.get('display_name') or me.get('id')}[/].")
    return 0


def cmd_doctor(args) -> int:
    import yt_dlp

    from tunevault import cookies
    from tunevault.download import js_runtimes

    ok = True
    try:
        settings, path = _settings(args)
    except Exception as exc:
        console.print(f"[red]config error:[/] {exc}")
        return 1
    console.print(f"tunevault {__version__}, yt-dlp {yt_dlp.version.__version__}")
    console.print(f"config: {path or 'none (using defaults)'}")
    console.print(f"output: {settings.output_dir}")

    ff = shutil.which("ffmpeg")
    console.print(f"ffmpeg: {ff or '[red]missing[/]'}")
    ok &= bool(ff)
    js = [k for k in js_runtimes() if shutil.which(k)]
    console.print(f"JavaScript runtime for YouTube: {', '.join(js) or '[yellow]none (install deno or node)[/]'}")

    if settings.cookies_file:
        try:
            doms = cookies.domains(settings.cookies_file)
        except cookies.CookieError as exc:
            console.print(f"[red]cookies:[/] {exc}")
            return 1
        yt = cookies.has_youtube_login(settings.cookies_file)
        sp = cookies.has_spotify_login(settings.cookies_file)
        console.print(f"cookies: {settings.cookies_file}")
        console.print(f"  YouTube / YouTube Music sign-in: {'[green]yes[/]' if yt else '[yellow]no[/]'}")
        console.print(f"  Spotify sign-in (sp_dc): {'[green]yes[/]' if sp else '[yellow]no[/]'}")
        extra = [d for d in doms if not d.endswith(("youtube.com", "spotify.com", "google.com"))]
        if extra:
            console.print(f"  [yellow]also holds logins for {len(extra)} other sites[/] "
                          f"({', '.join(extra[:5])}{'...' if len(extra) > 5 else ''}). "
                          "Export only youtube.com and spotify.com to limit what a leak exposes.")
    elif settings.cookies_from_browser:
        console.print(f"cookies: from browser {settings.cookies_from_browser} (YouTube only)")
    else:
        console.print("cookies: none, so only public playlists and links will work")

    if settings.spotify_client_id:
        from tunevault.engine import SPOTIFY_TOKEN
        token = settings.state_dir / SPOTIFY_TOKEN
        state = "signed in" if token.exists() else "run `tunevault auth spotify`"
        console.print(f"Spotify API: app configured, {state}")
    return 0 if ok else 1


def cmd_web(args) -> int:
    from tunevault.web.server import serve

    settings, path = _settings(args)
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        console.print("[yellow]The dashboard has no login. Anyone who can reach this address "
                      "can start downloads and change settings.[/]")
    serve(settings, path or cfg.CONFIG_DIR / "config.toml", args.host, args.port,
          not args.no_browser, args.allow_host)
    return 0


def cmd_organize(args) -> int:
    from tunevault.organize import organize

    settings, _ = _settings(args)
    root = (args.folder or settings.output_dir).expanduser().resolve()
    verb = "Organizing" if args.apply else "Planning (nothing changes without --apply) for"
    extra = ", MusicBrainz lookups take about a second per song" if settings.musicbrainz else ""
    console.print(f"{verb} {root}{extra}")
    marks = {"move": "[cyan]>[/]", "ok": "[green]=[/]", "conflict": "[yellow]![/]", "error": "[red]x[/]"}
    counts: dict[str, int] = {}

    def on_item(item):
        counts[item.status] = counts.get(item.status, 0) + 1
        if item.status == "ok" and not item.matched:
            return
        mb = " [dim](MusicBrainz)[/]" if item.matched else ""
        line = f"{marks[item.status]} {item.src.relative_to(root).as_posix()}"
        if item.status != "ok":
            line += f"\n    -> {item.dest.relative_to(root).as_posix()}"
        if item.note:
            line += f" [dim]{item.note}[/]"
        console.print(line + mb, markup=True)

    items = organize(settings, root, use_musicbrainz=settings.musicbrainz, covers=args.covers,
                     apply=args.apply, on_item=on_item)
    matched = sum(1 for i in items if i.matched)
    moved = counts.get("move", 0)
    console.print(f"\n{len(items)} files: {moved} {'moved' if args.apply else 'to move'}, "
                  f"{counts.get('ok', 0)} already named right, {counts.get('conflict', 0)} name clashes, "
                  f"{counts.get('error', 0)} errors" + (f", {matched} matched on MusicBrainz" if
                                                        settings.musicbrainz else ""))
    return 0


def cmd_init(args) -> int:
    if args.path.exists():
        console.print(f"{args.path} already exists; not overwriting.")
        return 1
    args.path.write_text(cfg.EXAMPLE, encoding="utf-8")
    console.print(f"Wrote {args.path}. Edit it, then run `tunevault doctor`.")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    handlers = {"get": cmd_get, "list": cmd_list, "sync": cmd_sync, "auth": cmd_auth,
                "doctor": cmd_doctor, "init": cmd_init, "web": cmd_web,
                "organize": cmd_organize, "retry": cmd_retry}
    try:
        return handlers[args.command](args)
    except KeyboardInterrupt:
        console.print("\nStopped.")
        return 130
    except (ValueError, PermissionError, FileNotFoundError) as exc:
        console.print(f"[red]{exc}[/]")
        return 2
