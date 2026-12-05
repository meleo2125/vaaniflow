"""The built web app is served by the API. A redeploy must show up on the next visit."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import WEB_ROUTES, mount_web


@pytest.fixture
def web(tmp_path: Path) -> TestClient:
    (tmp_path / "index.html").write_text("<title>VaaniFlow</title>", encoding="utf-8")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app-abc123.js").write_text("1", encoding="utf-8")
    api = FastAPI()
    mount_web(api, tmp_path)
    return TestClient(api)


@pytest.mark.parametrize("route", WEB_ROUTES)
def test_every_page_is_revalidated_so_a_redeploy_shows_at_once(web: TestClient, route: str) -> None:
    page = web.get(route)
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-cache"


def test_assets_are_still_served(web: TestClient) -> None:
    assert web.get("/assets/app-abc123.js").status_code == 200
