"""What the browser is told about Google Drive import.

The browser opens Google's picker, fetches the picked files with its own
token, and uploads them as usual. The server's only part is to say whether a
Google project is set up and, if so, its three public values plus the largest
file this account may send, so a bigger one is skipped before it is
downloaded rather than refused after.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from graphrag.accounts import KeyOwner
from graphrag.api.app import create_app
from graphrag.config.settings import APICfg, AuthCfg, Secrets, Settings
from graphrag.container import Container

USER_KEY = "grk_drive-user"

DRIVE = {
    "GRAPHRAG_DRIVE_CLIENT_ID": "123-abc.apps.googleusercontent.com",
    "GRAPHRAG_DRIVE_API_KEY": " AIza-test-key ",
    "GRAPHRAG_DRIVE_APP_ID": "123456789012",
}


class _Keys:
    available = True

    async def resolve(self, key: str) -> KeyOwner | None:
        if key != USER_KEY:
            return None
        return KeyOwner(
            "33333333-3333-3333-3333-333333333333", "tenant-d", "user", "active", "d@example.com"
        )


def _client(tmp_path, monkeypatch, **env) -> TestClient:
    monkeypatch.chdir(tmp_path)
    settings = Settings(
        api=APICfg(docs_enabled=False, max_upload_mb=25), auth=AuthCfg(enabled=True)
    )
    app = create_app(Container(settings, Secrets(GRAPHRAG_ADMIN_KEY="k", **env)))
    app.state.key_store = _Keys()
    return TestClient(app, raise_server_exceptions=False)


HEADERS = {"Authorization": f"Bearer {USER_KEY}"}


def test_hidden_when_no_google_project_is_set_up(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    response = client.get("/ingest/drive-picker", headers=HEADERS)
    assert response.status_code == 404


@pytest.mark.parametrize("missing", sorted(DRIVE))
def test_hidden_when_any_of_the_three_is_missing(tmp_path, monkeypatch, missing):
    env = {k: v for k, v in DRIVE.items() if k != missing}
    client = _client(tmp_path, monkeypatch, **env)
    assert client.get("/ingest/drive-picker", headers=HEADERS).status_code == 404


def test_tells_a_signed_in_user_what_the_picker_needs(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, **DRIVE)
    response = client.get("/ingest/drive-picker", headers=HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body["client_id"] == DRIVE["GRAPHRAG_DRIVE_CLIENT_ID"]
    assert body["api_key"] == "AIza-test-key"          # pasted with spaces, served without
    assert body["app_id"] == DRIVE["GRAPHRAG_DRIVE_APP_ID"]
    # The smaller of the server's ceiling and this account's allowance.
    assert 0 < body["max_file_mb"] <= 25


def test_not_served_to_strangers(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, **DRIVE)
    assert client.get("/ingest/drive-picker").status_code == 401


def test_the_route_is_not_taken_for_a_job_id(tmp_path, monkeypatch):
    # `/ingest/{job_id}` would match "drive-picker" if it were registered first.
    client = _client(tmp_path, monkeypatch)
    response = client.get("/ingest/drive-picker", headers=HEADERS)
    assert "not set up" in response.json().get("detail", "")
