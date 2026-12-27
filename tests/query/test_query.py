import copy
import json
import random
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from clinical.query import engine
from clinical.query.api import create_app
from clinical.query.engine import REFUSAL

ROOT = Path(engine.__file__).parents[1]
QUESTION = json.loads((ROOT / "query/research_question.json").read_text())
DAY0 = date(2000, 1, 1)


class Store:
    """A made-up store. Days are counted from DAY0."""

    def __init__(self, folder):
        self.path = str(folder / "store.duckdb")
        self.rows = {"patients": [], "conditions": [], "medications": [], "observations": []}

    def patient(self, drugs=((0, 40),), labs=((1, 6.0),), diabetes=True):
        pid = f"p{len(self.rows['patients'])}"
        self.rows["patients"].append((pid, "F"))
        if diabetes:
            self.rows["conditions"].append((pid, "44054006", "Diabetes", DAY0, None, 40))
        for day, age in drugs:
            self.rows["medications"].append(
                (pid, "1", "Metformin", "metformin", DAY0 + timedelta(day), None, age))
        for day, value in labs:
            self.rows["observations"].append(
                (pid, "4548-4", "HbA1c", DAY0 + timedelta(day), value, None, "%", 40))

    def client(self):
        if not Path(self.path).exists():
            with duckdb.connect(self.path) as db:
                db.execute((ROOT / "schema.sql").read_text())
                for table, rows in self.rows.items():
                    if rows:
                        db.executemany(
                            f"INSERT INTO {table} VALUES ({','.join('?' * len(rows[0]))})", rows)
        return TestClient(create_app(self.path))


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


def ask(client, *criteria):
    return client.post("/count", json={"criteria": list(criteria)})


def assert_refused(response):
    assert (response.status_code, response.json()) == (403, {"detail": REFUSAL})


DIABETES = {"type": "diagnosis", "code": "44054006"}
METFORMIN = {"type": "drug", "code": "metformin"}


@pytest.mark.parametrize("extra, counted", [
    ({}, True),
    ({"labs": [(0, 9.0)]}, False),                 # same day as the first metformin
    ({"labs": [(1, 5.7)]}, False),                 # exactly 5.7
    ({"labs": [(1, 5.71)]}, True),
    ({"labs": [(1, None)]}, False),                # text result
    ({"labs": [(-5, 9.0), (3, 5.0)]}, False),      # high only before metformin
    ({"labs": []}, False),
    ({"drugs": [(0, 18)]}, True),
    ({"drugs": [(0, 17)]}, False),
    ({"drugs": [(0, 17), (400, 18)], "labs": [(500, 9.0)]}, False),  # adult only later
    ({"drugs": [(9, 40), (0, 40)], "labs": [(5, 9.0)]}, True),       # rows out of order
    ({"drugs": []}, False),
    ({"diabetes": False}, False),
])
def test_research_question(store, extra, counted):
    for _ in range(10):
        store.patient()
    store.patient(**extra)
    response = store.client().post("/count", json=QUESTION)
    assert response.json() == {"count": 11 if counted else 10}


def test_matches_a_plain_python_count(store):
    rng, expected = random.Random(1), 0
    for _ in range(500):
        drugs = [(d, 17 + d // 10) for d in rng.sample(range(30), rng.randint(0, 3))]
        labs = [(rng.randrange(30), rng.choice([5.6, 5.7, 5.8])) for _ in range(rng.randint(0, 3))]
        diabetes = rng.random() < 0.7
        store.patient(drugs, labs, diabetes)
        if drugs and diabetes and min(drugs)[1] >= 18:
            expected += any(d > min(drugs)[0] and v > 5.7 for d, v in labs)
    assert store.client().post("/count", json=QUESTION).json() == {"count": expected}


@pytest.mark.parametrize("size", [0, 1, 9])
def test_small_counts_get_one_identical_refusal(store, size):
    for _ in range(size):
        store.patient()
    assert_refused(ask(store.client(), DIABETES))


def test_ten_is_answered(store):
    for _ in range(10):
        store.patient()
    assert ask(store.client(), DIABETES).json() == {"count": 10}


@pytest.mark.parametrize("wide_first", [True, False])
@pytest.mark.parametrize("gap, allowed", [(0, False), (1, False), (9, False), (10, True)])
def test_overlap_guard(store, gap, allowed, wide_first):
    """Subtracting the two counts would reveal `gap` patients without metformin."""
    for _ in range(20):
        store.patient()
    for _ in range(gap):
        store.patient(drugs=[])
    client = store.client()
    wide, narrow = [DIABETES], [DIABETES, METFORMIN]
    first, second = (wide, narrow) if wide_first else (narrow, wide)
    assert ask(client, *first).status_code == 200
    if allowed:
        assert ask(client, *second).status_code == 200
    else:
        assert_refused(ask(client, *second))
        assert_refused(ask(store.client(), *second))  # still refused after a restart
    assert ask(client, *first).status_code == 200


def test_singling_out_one_patient(store):
    """Everyone started metformin at 40 except one patient aged 73."""
    for _ in range(30):
        store.patient()
    store.patient(drugs=[(0, 73)])
    client = store.client()
    assert_refused(ask(client, {**METFORMIN, "min_age": 73, "max_age": 73}))
    assert ask(client, METFORMIN).json() == {"count": 31}
    assert_refused(ask(client, {**METFORMIN, "max_age": 72}))


def test_same_query_reworded_is_still_answered(store):
    for _ in range(12):
        store.patient()
    client = store.client()
    client.post("/count", json=QUESTION)
    drug, diagnosis, lab = copy.deepcopy(QUESTION["criteria"])
    drug["name"] = lab["after"] = "m"
    assert ask(client, diagnosis, drug, lab).json() == {"count": 12}


def test_history_holds_no_patients_or_counts(store):
    for _ in range(12):
        store.patient()
    ask(store.client(), DIABETES)
    saved = Path(store.path + ".answered.jsonl").read_text()
    assert json.loads(saved) == {"criteria": [DIABETES]}


@pytest.mark.parametrize("criteria, message", [
    ([], "at least 1 item"),
    ([{"type": "patient", "code": "p1"}], "'diagnosis', 'drug' or 'lab'"),
    ([{"type": "lab"}], "Field required"),
    ([{"type": "drug", "code": " "}], "at least 1 character"),
    ([{**DIABETES, "patient_id": "p1"}], "Extra inputs are not permitted"),
    ([{**DIABETES, "above": 5}], "only work on a lab"),
    ([{"type": "lab", "code": "x", "above": "high"}], "valid number"),
    ([{"type": "lab", "code": "x", "above": 9, "below": 5}], "lower value limit"),
    ([{**DIABETES, "min_age": -1}], "greater than or equal to 0"),
    ([{**DIABETES, "min_age": 50, "max_age": 40}], "min_age is above max_age"),
    ([{**DIABETES, "after": "nothing"}], "no earlier criterion"),
    ([{**DIABETES, "name": "a"}, {**METFORMIN, "name": "a"}], "two criteria are named"),
])
def test_malformed_queries_are_rejected_clearly(store, criteria, message):
    response = ask(store.client(), *criteria)
    assert response.status_code == 422
    assert message in response.text


@pytest.mark.parametrize("name, counted", [
    ("glipizide / metformin", True), ("metformin / sitagliptin", True), ("metforminol", False)])
def test_drug_matches_any_whole_ingredient(store, name, counted):
    for _ in range(12):
        store.patient()
    row = store.rows["medications"][0]
    store.rows["medications"][0] = (*row[:3], name, *row[4:])
    expected = 12 if counted else 11
    assert ask(store.client(), METFORMIN).json() == {"count": expected}


def test_sql_in_a_code_is_only_text(store):
    for _ in range(12):
        store.patient()
    assert_refused(ask(store.client(), {"type": "drug", "code": "x' OR 1=1 --"}))
