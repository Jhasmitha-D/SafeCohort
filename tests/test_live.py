import json

import pytest
from fastapi.testclient import TestClient

from clinical.live import DIABETES, NOTICE, QUESTION, prepare
from clinical.query.api import create_app


def test_visitors_cannot_block_the_main_examples(tmp_path):
    client = TestClient(create_app(str(prepare(tmp_path)), notice=NOTICE))
    assert NOTICE in client.get("/").text
    assert client.head("/").status_code == 200
    # One patient fewer than everyone with diabetes would give that patient away.
    for age in range(20, 80):
        client.post("/count", json={"criteria": [{**DIABETES, "max_age": age}]})
    assert client.post("/count", json=json.loads(QUESTION.read_text())).json() == {"count": 120}
    assert client.post("/count", json={"criteria": [DIABETES]}).json() == {"count": 200}
    high = {"type": "lab", "code": "4548-4", "above": 5.7}
    assert client.post("/count", json={"criteria": [high]}).json() == {"count": 150}


@pytest.mark.parametrize("body, status", [
    (b'{"criteria": "' + b"x" * 20_000 + b'"}', 413),
    (b'{"criteria": [{"type": "drug", "code": "\\ud800"}]}', 422),
    (b'{"criteria": [{"type": "drug", "code": "a", "\\ud800": 1}]}', 422),
    (b'{"criteria": [{"type": "lab", "code": "secret-text", "above": 1e999}]}', 422),
    (b"[" * 9_000, 422),
])
def test_hostile_requests_get_a_short_clear_error(tmp_path, body, status):
    client = TestClient(create_app(str(prepare(tmp_path))), raise_server_exceptions=False)
    reply = client.post("/count", content=body, headers={"content-type": "application/json"})
    assert reply.status_code == status or (status, reply.status_code) == (422, 400)
    assert len(reply.content) < 1_000 and b"secret-text" not in reply.content
