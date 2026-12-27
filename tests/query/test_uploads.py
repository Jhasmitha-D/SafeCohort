import io
import os
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from clinical.live import DIABETES
from clinical.pipeline.run import build
from clinical.query.api import create_app
from clinical.sample import write_sample


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    folder = tmp_path_factory.mktemp("upload") / "data"
    write_sample(folder)
    return folder


@pytest.fixture
def client(tmp_path):
    app = create_app(str(tmp_path / "out" / "store.duckdb"), upload_key=str(tmp_path / "key"))
    with TestClient(app) as client:
        yield client


def ask(client):
    return client.post("/count", json={"criteria": [DIABETES]})


def open_files():
    return [os.readlink(link) for link in Path("/proc/self/fd").iterdir() if link.is_symlink()]


@pytest.mark.skipif(not Path("/proc/self/fd").exists(), reason="needs Linux to list open files")
def test_a_dataset_can_be_loaded_replaced_and_queried(client, sample, monkeypatch):
    assert ask(client).status_code == 409 and "Load a dataset" in client.get("/").text
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        for path in sample.iterdir():
            archive.write(path, path.name)
    assert client.put("/upload?number=0&name=data.zip", content=packed.getvalue()).status_code == 200
    summary = client.put("/build").json()
    assert dict(summary["read"])["patients.csv"] == {"patients": 3000}
    assert ask(client).json() == {"count": 310}

    # Windows can't replace a file that is open, so the server must let go of the store first.
    def build_and_look(files, store, *others):
        held.extend(link for link in open_files() if link.startswith(str(store)))
        return build(files, store, *others)

    held = []
    monkeypatch.setattr("clinical.query.uploads.build", build_and_look)
    assert client.get("/status").status_code == client.get("/quality").status_code == 200
    for path in sample.iterdir():
        assert client.put(f"/upload?number={len(path.name)}&name={path.name}", content=path.read_bytes()).is_success
    assert any(link.endswith("store.duckdb") for link in open_files())
    assert client.put("/build").status_code == 200 and held == []

    # A bad upload is explained, and the data loaded before stays.
    client.put("/upload?number=0&name=..%2F..%2Fnotes.csv", content=b"a,b\n1,2\n")
    reply = client.put("/build")
    assert reply.status_code == 400 and "no patient data" in reply.json()["message"]
    assert ask(client).json() == {"count": 310}
    assert client.put("/build").status_code == 400  # the raw files are gone


def test_uploads_are_off_unless_asked_for(tmp_path):
    client = TestClient(create_app(str(tmp_path / "none.duckdb")))
    assert client.put("/upload?number=0&name=a.csv", content=b"x").status_code in (404, 405)
    assert client.put("/build").status_code in (404, 405)
    assert "Load a dataset" not in client.get("/").text


def test_another_address_cannot_reach_the_upload_server(client):
    assert client.put("/build", headers={"host": "evil.example"}).status_code == 400


@pytest.mark.parametrize("name", ["..", "%00.csv", "a" * 300 + ".csv", "..%5C..%5Cx.csv", "%2Fetc%2Fx.csv"])
def test_odd_file_names_are_harmless(client, name):
    assert client.put(f"/upload?number=0&name={name}", content=b"a,b\n1,2\n").status_code == 200
    reply = client.put("/build")
    assert reply.status_code == 400 and "safecohort-" not in reply.text
