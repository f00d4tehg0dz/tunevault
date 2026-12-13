from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tunevault import config as cfg
from tunevault.web import server

H = {"X-Tunevault": "1"}

COOKIES = "\n".join([
    "# Netscape HTTP Cookie File",
    ".youtube.com\tTRUE\t/\tTRUE\t1999999999\t__Secure-3PAPISID\tfake",
    "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1999999999\tLOGIN_INFO\tfake",
    ".spotify.com\tTRUE\t/\tTRUE\t1999999999\tsp_dc\tfake",
    ".bank.example\tTRUE\t/\tTRUE\t1999999999\tsession\tsecret",
    "mail.example\tFALSE\t/\tTRUE\t1999999999\tsessionKey\tsecret",
]) + "\n"


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(cfg, "CONFIG_DIR", tmp_path / "conf")
    s = cfg.Settings()
    s.output_dir = tmp_path / "music"
    app = server.create_app(s, tmp_path / "conf" / "config.toml")
    return TestClient(app, base_url="http://127.0.0.1:8800")


def test_rejects_foreign_host(client):
    r = client.get("/api/settings", headers={"Host": "evil.example"})
    assert r.status_code == 403


def test_rejects_post_without_header(client):
    r = client.post("/api/jobs", json={"targets": ["yt:liked"]})
    assert r.status_code == 403


def test_settings_round_trip(client, tmp_path):
    r = client.put("/api/settings", headers=H, json={"bitrate": "320k", "sync": ["spotify:liked", " "]})
    assert r.status_code == 200, r.text
    assert r.json()["bitrate"] == "320k"
    assert r.json()["sync"] == ["spotify:liked"]
    assert 'bitrate = "320k"' in (tmp_path / "conf" / "config.toml").read_text(encoding="utf-8")


def test_settings_validation(client):
    assert client.put("/api/settings", headers=H, json={"format": "wma"}).status_code == 400
    assert client.put("/api/settings", headers=H, json={"sync": ["https://example.com"]}).status_code == 400
    assert client.put("/api/settings", headers=H, json={"nope": 1}).status_code == 400


def test_cookie_upload_keeps_only_needed_domains(client, tmp_path):
    r = client.post("/api/cookies", headers=H,
                    files={"file": ("cookies.txt", COOKIES.encode(), "text/plain")})
    assert r.status_code == 200, r.text
    assert r.json()["cookies"]["youtube"] and r.json()["cookies"]["spotify"]
    saved = (tmp_path / "conf" / "cookies.txt").read_text(encoding="utf-8")
    assert "sp_dc" in saved and "LOGIN_INFO" in saved
    assert "bank.example" not in saved and "mail.example" not in saved
    assert client.delete("/api/cookies", headers=H).status_code == 200
    assert not (tmp_path / "conf" / "cookies.txt").exists()


def test_job_validation(client):
    assert client.post("/api/jobs", headers=H, json={"targets": []}).status_code == 400
    assert client.post("/api/jobs", headers=H, json={"targets": ["nonsense"]}).status_code == 400


def test_static_index(client):
    r = client.get("/")
    assert r.status_code == 200 and "tunevault" in r.text
