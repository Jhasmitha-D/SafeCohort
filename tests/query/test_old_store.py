"""A store from an older version, or a damaged one, gets a clear message and never a traceback."""

import subprocess
import sys

import duckdb
import pytest
from fastapi.testclient import TestClient

from clinical.query.api import create_app
from clinical.query.engine import QUESTION, SCHEMA


@pytest.fixture(params=["older", "one column short", "damaged"])
def store(request, tmp_path):
    path = tmp_path / "clinical.duckdb"
    if request.param == "damaged":
        path.write_bytes(b"not a database" * 1000)
        return path
    with duckdb.connect(str(path)) as database:
        if request.param == "older":
            database.execute("CREATE TABLE patients (patient_id VARCHAR, gender VARCHAR)")
        else:
            database.execute(
                SCHEMA.read_text() + "; ALTER TABLE observations DROP COLUMN encounter_id"
            )
    return path


@pytest.mark.parametrize("extra", [["--api-only"], [str(QUESTION)]])
def test_the_commands_say_how_to_rebuild_it(store, extra):
    done = subprocess.run(
        [sys.executable, "-m", "clinical.query", str(store), *extra],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 1 and "Traceback" not in done.stderr
    assert f"python -m clinical PATH_TO_DATA --out {store}" in done.stderr


def test_the_upload_page_still_opens_and_asks_for_the_data(store, tmp_path):
    client = TestClient(create_app(str(store), upload_key=str(tmp_path / "key")))
    assert client.get("/").status_code == 200
    reply = client.get("/terms")
    assert reply.status_code == 409 and "Load the dataset again" in reply.json()["message"]
