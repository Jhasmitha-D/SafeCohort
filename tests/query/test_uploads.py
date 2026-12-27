import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from clinical.live import DIABETES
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


def test_a_dataset_can_be_loaded_and_queried(client, sample):
    assert ask(client).status_code == 409 and "Load a dataset" in client.get("/").text
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        for path in sample.iterdir():
            archive.write(path, path.name)
    assert client.put("/upload?number=0&name=data.zip", content=packed.getvalue()).status_code == 200
    summary = client.put("/build").json()
    assert dict(summary["read"])["patients.csv"] == {"patients": 3000}
    assert ask(client).json() == {"count": 310}

    # A bad upload is explained, and the data loaded before stays.
    client.put("/upload?number=0&name=..%2F..%2Fnotes.csv", content=b"a,b\n1,2\n")
    reply = client.put("/build")
    assert reply.status_code == 400 and "no patient data" in reply.json()["detail"]
    assert ask(client).json() == {"count": 310}
    assert client.put("/build").status_code == 400  # the raw files are gone


def test_uploads_are_off_unless_asked_for(tmp_path):
    client = TestClient(create_app(str(tmp_path / "none.duckdb")))
    assert client.put("/upload?number=0&name=a.csv", content=b"x").status_code in (404, 405)
    assert client.put("/build").status_code in (404, 405)
    assert "Load a dataset" not in client.get("/").text


def test_another_address_cannot_reach_the_upload_server(client):
    assert client.put("/build", headers={"host": "evil.example"}).status_code == 400
