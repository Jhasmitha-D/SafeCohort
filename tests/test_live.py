import json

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
