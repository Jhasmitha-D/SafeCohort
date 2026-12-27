import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from clinical.query.api import create_app
from clinical.query.pages import add_pages

BROWSER = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


@pytest.fixture(scope="module")
def client(dataset_store, tmp_path_factory):
    history = str(tmp_path_factory.mktemp("pages") / "history")
    return TestClient(create_app(dataset_store, history))


@pytest.mark.parametrize(
    "method, path, body, status, title",
    [
        ("GET", "/no/such<script>", None, 404, "Page not found"),
        ("GET", "/count", None, 405, "That doesn't work here"),
        ("POST", "/count", b"x" * 20_000, 413, "Query too long"),
        ("POST", "/count", b"{}", 422, "Invalid query"),
        (
            "POST",
            "/count",
            b'{"criteria": [{"type": "drug", "code": "metformin", "max_age": 1}]}',
            403,
            "Refused",
        ),
        (
            "POST",
            "/count",
            b'{"criteria": [{"type": "drug", "code": "nothing"}]}',
            404,
            "Page not found",
        ),
    ],
)
def test_errors_are_pages_for_people_and_json_for_scripts(
    client, method, path, body, status, title
):
    kind = {"content-type": "application/json"}
    page = client.request(method, path, content=body, headers={**kind, **BROWSER})
    assert page.status_code == status and title in page.text
    assert "<script" not in page.text and "<!-- " not in page.text
    data = client.request(method, path, content=body, headers=kind)
    assert data.status_code == status and data.json()["message"]
    assert data.json()["error"].replace("_", "").isalpha()
    assert data.headers.get("allow") == page.headers.get("allow")


def broken():
    raise RuntimeError("secret /data/path")


def test_a_crash_and_a_failed_check_never_say_why():
    app = FastAPI()
    add_pages(app, {"Patient data": broken})
    app.get("/crash")(broken)
    client = TestClient(app, raise_server_exceptions=False)
    for path, status, words in [
        ("/crash", 500, "Something went wrong"),
        ("/status", 503, "Not working"),
    ]:
        page, data = client.get(path, headers=BROWSER), client.get(path)
        assert page.status_code == data.status_code == status and words in page.text
        assert "secret" not in page.text + data.text
    assert data.json() == {"ok": False, "checks": {"Website": True, "Patient data": False}}


def test_status_and_style_work(client):
    assert "All systems working" in client.get("/status", headers=BROWSER).text
    assert client.get("/status").json()["ok"] and client.head("/status").status_code == 200
    assert client.get("/style.css").headers["content-type"].startswith("text/css")
