import pytest
from fastapi.testclient import TestClient

from newtalk.scheduler import daily_job


@pytest.fixture
def client():
    return TestClient(daily_job.app)


def test_root_serves_landing_not_redirect(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 200 and "NewzRing" in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"]


def test_existing_routes_are_not_shadowed(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/app/").status_code == 200
    assert client.get("/api/topics").status_code == 200
    assert client.post("/pipeline/run").status_code in (
        401,
        503,
    )  # admin guard, not a 404 from the landing mount


def test_static_assets_robots_and_cache(client):
    assert client.get("/robots.txt").status_code == 200
    css = client.get("/styles.css")
    assert css.status_code == 200 and "immutable" in css.headers.get(
        "cache-control", ""
    )
    assert "max-age=300" in client.get("/").headers["cache-control"]


def test_app_keeps_its_own_headers(client):
    r = client.get("/app/")
    assert r.headers["cache-control"] == "no-cache"
    assert "connect-src 'self' wss: ws:" in r.headers["content-security-policy"]
