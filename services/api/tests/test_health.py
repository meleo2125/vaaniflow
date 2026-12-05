from fastapi.testclient import TestClient

from app.main import app


def test_health_ok() -> None:
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_built_web_app_is_served_with_client_routes(tmp_path) -> None:
    from fastapi import FastAPI

    from app.main import mount_web

    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<title>VaaniFlow</title>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    api = FastAPI()
    mount_web(api, tmp_path)
    client = TestClient(api)
    for route in ("/", "/rep", "/trace", "/erp"):
        assert "VaaniFlow" in client.get(route).text
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert client.get("/assets/missing.js").status_code == 404


def test_missing_web_build_adds_no_routes(tmp_path) -> None:
    from fastapi import FastAPI

    from app.main import mount_web

    api = FastAPI()
    mount_web(api, tmp_path / "dist")
    assert TestClient(api).get("/rep").status_code == 404
