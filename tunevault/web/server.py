"""Local web dashboard: everything the CLI does, from a browser.

Runs on 127.0.0.1 by default. It can change settings and start downloads, so
requests from other websites are refused: the Host header must be the
dashboard's own address and every state-changing request must carry an
`X-Tunevault` header, which a cross-site form or fetch cannot add without a
CORS preflight that this server never approves.
"""

from __future__ import annotations

import copy
import itertools
import queue
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from tunevault import __version__, cookies
from tunevault import config as cfg
from tunevault.config import Settings
from tunevault.engine import Engine, Outcome, kind_of

STATIC = Path(__file__).parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}
KEEP_COOKIE_DOMAINS = ("youtube.com", "google.com", "spotify.com")


# ------------------------------------------------------------------------ jobs
@dataclass
class Job:
    id: int
    targets: list[str]
    dry_run: bool
    overrides: dict
    status: str = "queued"  # queued | running | done | cancelled | error
    created: float = field(default_factory=time.time)
    finished: float | None = None
    events: list[dict] = field(default_factory=list)
    counts: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    def summary(self) -> dict:
        return {
            "id": self.id, "targets": self.targets, "dry_run": self.dry_run,
            "overrides": self.overrides, "status": self.status, "created": self.created,
            "finished": self.finished, "counts": dict(self.counts), "errors": list(self.errors),
            "event_count": len(self.events),
        }


class JobRunner:
    def __init__(self, app_state: AppState):
        self.state = app_state
        self.jobs: dict[int, Job] = {}
        self._ids = itertools.count(1)
        self._queue: queue.Queue[Job] = queue.Queue()
        self._cond = threading.Condition()
        threading.Thread(target=self._worker, daemon=True, name="tunevault-jobs").start()

    def submit(self, targets: list[str], dry_run: bool, overrides: dict) -> Job:
        job = Job(next(self._ids), targets, dry_run, overrides)
        self.jobs[job.id] = job
        self._queue.put(job)
        return job

    def _emit(self, job: Job, event: dict) -> None:
        with self._cond:
            event["n"] = len(job.events)
            job.events.append(event)
            self._cond.notify_all()

    def wait(self, job: Job, after: int, timeout: float = 15.0) -> None:
        with self._cond:
            self._cond.wait_for(
                lambda: len(job.events) > after or job.status in ("done", "cancelled", "error"),
                timeout=timeout,
            )

    def _worker(self) -> None:
        while True:
            job = self._queue.get()
            if job.cancel.is_set():
                job.status = "cancelled"
                self._emit(job, {"type": "end", "status": job.status})
                continue
            job.status = "running"
            self._emit(job, {"type": "start"})
            try:
                self._run(job)
                job.status = "cancelled" if job.cancel.is_set() else "done"
            except Exception as exc:  # never let one job kill the worker
                job.status = "error"
                job.errors.append(str(exc))
            job.finished = time.time()
            self._emit(job, {"type": "end", "status": job.status, "counts": job.counts,
                             "errors": job.errors})

    def _run(self, job: Job) -> None:
        settings = apply_overrides(self.state.settings, job.overrides)
        engine = Engine(settings)

        def on_collection(col):
            self._emit(job, {"type": "collection", "name": col.name, "total": len(col.tracks),
                             "origin": col.origin.value})

        def on_outcome(o: Outcome):
            job.counts[o.status] = job.counts.get(o.status, 0) + 1
            self._emit(job, {"type": "track", "status": o.status, "title": o.track.title,
                             "artist": o.track.artist, "detail": o.detail,
                             "path": str(o.path) if o.path else None})

        try:
            report = engine.run(job.targets, dry_run=job.dry_run, on_collection=on_collection,
                                on_outcome=on_outcome, cancel=job.cancel)
            job.errors.extend(report.errors)
            for err in report.errors:
                self._emit(job, {"type": "error", "message": err})
        finally:
            engine.close()


# ----------------------------------------------------------------------- state
class AppState:
    def __init__(self, settings: Settings, config_path: Path):
        self.settings = settings
        self.config_path = config_path
        self.lock = threading.Lock()
        self.runner = JobRunner(self)

    def save(self) -> None:
        cfg.save(self.settings, self.config_path)


def apply_overrides(base: Settings, overrides: dict) -> Settings:
    s = copy.deepcopy(base)
    if overrides.get("format"):
        s.format = overrides["format"]
    if overrides.get("bitrate"):
        s.bitrate = overrides["bitrate"]
    if overrides.get("playlist_folders") is not None:
        s.playlist_folders = bool(overrides["playlist_folders"])
    if overrides.get("history_limit") is not None:
        s.history_limit = int(overrides["history_limit"])
    if overrides.get("all_videos"):
        s.history_music_only = False
    if overrides.get("keep_video_audio"):
        s.prefer_ytmusic_audio = False
    cfg.validate(s)
    return s


EDITABLE = {
    "output_dir": Path, "filename": str, "playlist_folders": bool, "write_m3u": bool,
    "format": str, "bitrate": str, "threads": int, "cookies_file": Path,
    "cookies_from_browser": str, "history_limit": int, "history_music_only": bool,
    "prefer_ytmusic_audio": bool, "sync": list, "spotify_client_id": str,
    "spotify_client_secret": str, "spotify_redirect_uri": str,
}


def settings_json(s: Settings) -> dict:
    out = {}
    for key in EDITABLE:
        value = getattr(s, key)
        out[key] = str(value) if isinstance(value, Path) else value
    out["spotify_client_secret"] = "********" if s.spotify_client_secret else None
    return out


def status_json(state: AppState) -> dict:
    s = state.settings
    from tunevault.download import js_runtimes
    from tunevault.library import Library

    info = {
        "version": __version__,
        "config_path": str(state.config_path),
        "output_dir": str(s.output_dir),
        "ffmpeg": shutil.which("ffmpeg"),
        "js_runtime": [k for k in js_runtimes() if shutil.which(k)],
        "cookies": None,
        "spotify_api": bool(s.spotify_client_id),
        "archived": 0,
    }
    if s.cookies_file:
        try:
            info["cookies"] = {
                "path": str(s.cookies_file),
                "youtube": cookies.has_youtube_login(s.cookies_file),
                "spotify": cookies.has_spotify_login(s.cookies_file),
            }
        except cookies.CookieError as exc:
            info["cookies"] = {"path": str(s.cookies_file), "error": str(exc)}
    elif s.cookies_from_browser:
        info["cookies"] = {"browser": s.cookies_from_browser, "youtube": True, "spotify": False}
    if s.archive_path.exists():
        lib = Library(s.output_dir, s.archive_path)
        try:
            info["archived"] = lib.count()
        finally:
            lib.close()
    return info


# ------------------------------------------------------------------------- app
def create_app(settings: Settings, config_path: Path, allowed_hosts: set[str] | None = None) -> FastAPI:
    app = FastAPI(title="tunevault", version=__version__, docs_url=None, redoc_url=None)
    state = AppState(settings, config_path)
    app.state.tv = state
    hosts = LOCAL_HOSTS | (allowed_hosts or set())

    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = (request.headers.get("host") or "").rsplit(":", 1)[0]
        if host not in hosts:
            return JSONResponse({"detail": "unexpected Host header"}, status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-tunevault") != "1":
            return JSONResponse({"detail": "missing X-Tunevault header"}, status_code=403)
        return await call_next(request)

    # ---------------------------------------------------------------- status
    @app.get("/api/status")
    async def get_status():
        return await run_in_threadpool(status_json, state)

    @app.get("/api/settings")
    def get_settings():
        return settings_json(state.settings)

    @app.put("/api/settings")
    async def put_settings(request: Request):
        body = await request.json()
        with state.lock:
            new = copy.deepcopy(state.settings)
            for key, value in body.items():
                if key not in EDITABLE:
                    raise HTTPException(400, f"unknown setting {key}")
                if key == "spotify_client_secret" and value == "********":
                    continue
                kind = EDITABLE[key]
                if value in ("", None):
                    value = None if key not in ("sync",) else []
                elif kind is Path:
                    value = Path(str(value)).expanduser()
                elif kind is int:
                    value = int(value)
                elif kind is bool:
                    value = bool(value)
                elif kind is list:
                    value = [str(v).strip() for v in value if str(v).strip()]
                if value is None and key in ("output_dir", "filename", "format", "bitrate"):
                    raise HTTPException(400, f"{key} cannot be empty")
                setattr(new, key, value)
            try:
                cfg.validate(new)
                for target in new.sync:
                    kind_of(target)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            state.settings = new
            state.save()
        return settings_json(state.settings)

    @app.post("/api/cookies")
    async def upload_cookies(file: UploadFile):
        raw = (await file.read()).decode("utf-8", errors="replace")
        kept = filter_cookies(raw)
        if len(kept) <= 1:
            raise HTTPException(400, "no youtube.com or spotify.com cookies in that file")
        dest = cfg.CONFIG_DIR / "cookies.txt"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("\n".join(kept) + "\n", encoding="utf-8")
        cookies.load_jar.cache_clear()
        with state.lock:
            state.settings.cookies_file = dest
            state.save()
        return await run_in_threadpool(status_json, state)

    @app.delete("/api/cookies")
    def delete_cookies():
        with state.lock:
            path = state.settings.cookies_file
            if path and path.parent == cfg.CONFIG_DIR and path.exists():
                path.unlink()
            state.settings.cookies_file = None
            state.save()
        cookies.load_jar.cache_clear()
        return {"ok": True}

    # ------------------------------------------------------------- preview
    @app.post("/api/preview")
    async def preview(request: Request):
        body = await request.json()
        target = str(body.get("target", "")).strip()
        try:
            kind_of(target)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        settings = apply_overrides(state.settings, body.get("overrides") or {})

        def work():
            engine = Engine(settings)
            try:
                cols = engine.resolve(target)
                return [{
                    "name": c.name, "origin": c.origin.value, "url": c.url,
                    "tracks": [{
                        "title": t.title, "artist": t.artist, "album": t.album,
                        "duration": t.duration, "have": bool(engine.library.existing(t)),
                    } for t in c.tracks],
                } for c in cols]
            finally:
                engine.close()

        try:
            return await run_in_threadpool(work)
        except (ValueError, PermissionError) as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, str(exc).strip().splitlines()[-1][:300]) from exc

    # ---------------------------------------------------------------- jobs
    @app.post("/api/jobs")
    async def create_job(request: Request):
        body = await request.json()
        targets = [str(t).strip() for t in body.get("targets", []) if str(t).strip()]
        if body.get("sync"):
            targets = list(state.settings.sync)
        if not targets:
            raise HTTPException(400, "nothing to download")
        try:
            for t in targets:
                kind_of(t)
            apply_overrides(state.settings, body.get("overrides") or {})
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not shutil.which("ffmpeg") and not body.get("dry_run"):
            raise HTTPException(400, "ffmpeg is not installed or not on PATH")
        job = state.runner.submit(targets, bool(body.get("dry_run")), body.get("overrides") or {})
        return job.summary()

    @app.get("/api/jobs")
    def list_jobs():
        return [j.summary() for j in sorted(state.runner.jobs.values(), key=lambda j: -j.id)]

    def _job(job_id: int) -> Job:
        job = state.runner.jobs.get(job_id)
        if not job:
            raise HTTPException(404, "no such job")
        return job

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: int):
        job = _job(job_id)
        return {**job.summary(), "events": job.events}

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: int):
        job = _job(job_id)
        job.cancel.set()
        return job.summary()

    @app.get("/api/jobs/{job_id}/events")
    async def job_events(job_id: int, after: int = -1):
        import json

        job = _job(job_id)

        async def stream():
            seen = after
            while True:
                await run_in_threadpool(state.runner.wait, job, seen + 1)
                new = job.events[seen + 1:]
                for ev in new:
                    yield f"data: {json.dumps(ev)}\n\n"
                    seen = ev["n"]
                if job.status in ("done", "cancelled", "error") and seen >= len(job.events) - 1:
                    return
                if not new:
                    yield ": keep-alive\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})

    # ------------------------------------------------------------- library
    @app.get("/api/library")
    def library(q: str = "", limit: int = 500):
        from tunevault.library import Library

        s = state.settings
        lib = Library(s.output_dir, s.archive_path)
        try:
            rows = lib.rows(q, limit)
        finally:
            lib.close()
        for r in rows:
            r["exists"] = Path(r["path"]).exists()
            r["name"] = Path(r["path"]).name
            r.pop("path")
        return rows

    @app.get("/api/library/file")
    def library_file(key: str):
        from tunevault.library import Library

        s = state.settings
        lib = Library(s.output_dir, s.archive_path)
        try:
            match = [r for r in lib.rows(limit=100000) if r["key"] == key]
        finally:
            lib.close()
        if not match or not Path(match[0]["path"]).is_file():
            raise HTTPException(404, "file not found")
        return FileResponse(match[0]["path"])

    @app.get("/api/failed")
    def failed():
        log = state.settings.output_dir / ".tunevault" / "failed.txt"
        if not log.exists():
            return []
        out = []
        for line in log.read_text(encoding="utf-8").splitlines():
            parts = line.split("\t")
            if len(parts) >= 4:
                out.append({"status": parts[0], "track": parts[1], "key": parts[2], "detail": parts[3]})
        return out

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app


def filter_cookies(raw: str) -> list[str]:
    """Keep only the cookies tunevault needs from a Netscape cookies.txt."""
    kept = ["# Netscape HTTP Cookie File"]
    for line in raw.splitlines():
        if not line.strip() or (line.startswith("#") and not line.startswith("#HttpOnly_")):
            continue
        domain = line.split("\t", 1)[0].removeprefix("#HttpOnly_").lstrip(".")
        if any(domain == d or domain.endswith("." + d) for d in KEEP_COOKIE_DOMAINS):
            kept.append(line)
    return kept


def serve(settings: Settings, config_path: Path, host: str, port: int, open_browser: bool,
          extra_hosts: list[str] | None = None) -> None:
    import webbrowser

    import uvicorn

    allowed = set(extra_hosts or [])
    if host not in ("0.0.0.0", "::"):
        allowed.add(host)
    app = create_app(settings, config_path, allowed)
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}/"
    if open_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    print(f"tunevault dashboard on {url}  (Ctrl+C to stop)")
    uvicorn.run(app, host=host, port=port, log_level="warning")
