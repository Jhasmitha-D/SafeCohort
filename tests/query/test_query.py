import copy
import itertools
import json
import random
import subprocess
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from clinical.query import engine, messages
from clinical.query.api import create_app
from clinical.query.engine import PrivateCounter
from clinical.query.model import Query

ROOT = Path(engine.__file__).parents[1]
QUESTION = json.loads((ROOT / "query/research_question.json").read_text())
DAY0 = date(2000, 1, 1)


def event(patient_id, code, description, **others):
    return {"patient_id": patient_id, "code": code, "description": description, **others}


class Store:
    """A generated store, with days counted from DAY0."""

    def __init__(self, folder, dataset="d1"):
        self.dataset = dataset
        self.path = str(folder / "store.duckdb")
        self.rows = {"patients": [], "conditions": [], "medications": [], "observations": []}
        for _ in range(15):
            self.patient(drugs=[], labs=[], diabetes=False)

    def patient(self, drugs=((0, 40),), labs=((1, 5.0),), diabetes=True, age=40):
        patient_id = f"p{len(self.rows['patients'])}"
        self.rows["patients"].append({"patient_id": patient_id, "gender": "F"})
        if diabetes:
            self.rows["conditions"].append(
                event(patient_id, "44054006", "Diabetes", start_date=DAY0, age_at_start=age)
            )
        for day, age in drugs:
            self.rows["medications"].append(
                event(
                    patient_id,
                    "1",
                    "Metformin",
                    generic_name="metformin",
                    start_date=DAY0 + timedelta(day),
                    age_at_start=age,
                )
            )
        for day, value in labs:
            self.rows["observations"].append(
                event(
                    patient_id,
                    "4548-4",
                    "HbA1c",
                    obs_date=DAY0 + timedelta(day),
                    value_num=value,
                    unit="%",
                    age_at_obs=40,
                )
            )

    def client(self):
        if not Path(self.path).exists():
            with duckdb.connect(self.path) as database:
                database.execute((ROOT / "schema.sql").read_text())
                database.execute("INSERT INTO dataset VALUES (?)", [self.dataset])
                for table, rows in self.rows.items():
                    if rows:
                        marks = ", ".join("?" * len(rows[0]))
                        database.executemany(
                            f"INSERT INTO {table} ({', '.join(rows[0])}) VALUES ({marks})",
                            [list(row.values()) for row in rows],
                        )
        return TestClient(create_app(self.path))


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


def ask(client, *criteria):
    return client.post("/count", json={"criteria": list(criteria)})


def assert_refused(response):
    """Everything but the repeated query must be the same, whichever rule applied."""
    reply = response.json()
    assert response.status_code == 403 and reply.pop("you_asked")
    expected = messages.refusal(Query(criteria=[DIABETES]), [], engine.MIN_COUNT)
    del expected["you_asked"]
    assert reply == expected


DIABETES = {"type": "diagnosis", "code": "44054006"}
METFORMIN = {"type": "drug", "code": "metformin"}
HIGH = ((1, 6.0),)


@pytest.mark.parametrize(
    "extra, counted",
    [
        ({"labs": HIGH}, True),
        ({"labs": [(0, 9.0)]}, False),
        ({"labs": [(1, 5.7)]}, False),
        ({"labs": [(1, 5.71)]}, True),
        ({"labs": [(1, None)]}, False),
        ({"labs": [(-5, 9.0), (3, 5.0)]}, False),
        ({"labs": []}, False),
        ({"drugs": [(0, 18)], "labs": HIGH}, True),
        ({"drugs": [(0, 17)], "labs": HIGH}, False),
        ({"drugs": [(0, 17), (400, 18)], "labs": [(500, 9.0)]}, False),
        ({"drugs": [(9, 40), (0, 40)], "labs": [(5, 9.0)]}, True),
        ({"drugs": [], "labs": HIGH}, False),
        ({"diabetes": False, "labs": HIGH}, False),
    ],
)
def test_research_question(store, extra, counted):
    for _ in range(10):
        store.patient(labs=HIGH)
        store.patient()
    store.patient(**extra)
    response = store.client().post("/count", json=QUESTION)
    assert response.json() == {"count": 11 if counted else 10}


def test_matches_a_plain_python_count(store):
    random_numbers, expected = random.Random(1), 0
    for _ in range(500):
        drugs = [
            (day, 17 + day // 10)
            for day in random_numbers.sample(range(30), random_numbers.randint(0, 3))
        ]
        labs = [
            (random_numbers.randrange(30), random_numbers.choice([5.6, 5.7, 5.8]))
            for _ in range(random_numbers.randint(0, 3))
        ]
        diabetes = random_numbers.random() < 0.7
        store.patient(drugs, labs, diabetes)
        if drugs and diabetes and min(drugs)[1] >= 18:
            expected += any(day > min(drugs)[0] and value > 5.7 for day, value in labs)
    assert store.client().post("/count", json=QUESTION).json() == {"count": expected}


def assert_unknown(response):
    reply = response.json()
    assert (response.status_code, reply["error"], reply["did_you_mean"]) == (
        404,
        "unknown_term",
        [],
    )


@pytest.mark.parametrize("size", [0, 1, 9])
def test_a_rare_code_looks_the_same_as_one_that_does_not_exist(store, size):
    for _ in range(size):
        store.patient()
    client = store.client()
    assert_unknown(ask(client, DIABETES))
    assert client.get("/terms").json() == []


@pytest.mark.parametrize("size", [0, 1, 9])
def test_small_counts_get_one_identical_refusal(store, size):
    for _ in range(20):
        store.patient()
    for _ in range(size):
        store.patient(age=70)
    assert_refused(ask(store.client(), {**DIABETES, "min_age": 60}))


def test_names_can_be_searched(store):
    for _ in range(10):
        store.patient()
    assert store.client().get("/terms").json() == [
        {"type": "diagnosis", "code": "44054006", "name": "Diabetes", "unit": None},
        {"type": "drug", "code": "metformin", "name": "metformin", "unit": None},
        {"type": "lab", "code": "4548-4", "name": "HbA1c", "unit": "%"},
    ]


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
        assert_refused(ask(store.client(), *second))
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


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 2, 0)])
def test_three_queries_cannot_isolate_one_patient(store, order):
    """All, minus up to 49, minus from 51 would leave the one patient aged 50."""
    for age in [40] * 30 + [50] + [60] * 30:
        store.patient(age=age)
    client = store.client()
    queries = [DIABETES, {**DIABETES, "max_age": 49}, {**DIABETES, "min_age": 51}]
    assert [ask(client, queries[position]).status_code for position in order] == [200, 200, 403]


def test_an_empty_group_is_as_private_as_a_small_one(store):
    """Up to 49 plus from 51 giving exactly everyone would tell that no patient is 50."""
    for age in [40] * 30 + [60] * 30:
        store.patient(age=age)
    client = store.client()
    queries = [DIABETES, {**DIABETES, "max_age": 49}, {**DIABETES, "min_age": 51}]
    assert [ask(client, query).status_code for query in queries][-1] == 403


def test_overlapping_queries_that_cannot_be_combined_are_answered(store):
    """Three patients fit both queries, but no sum of the two counts shows that."""
    for drugs, high in (
        [([(0, 40)], False)] * 40 + [([], True)] * 40 + [([(0, 40)], True)] * 3 + [([], False)] * 40
    ):
        store.patient(drugs=drugs, labs=[(1, 6.0 if high else 5.0)], diabetes=False)
    client = store.client()
    high = {"type": "lab", "code": "4548-4", "above": 5.7}
    assert ask(client, METFORMIN).json() == {"count": 43}
    assert ask(client, high).json() == {"count": 43}
    assert_refused(ask(client, METFORMIN, high))


def test_no_sum_of_answered_counts_describes_a_small_group(store):
    """Tries every way to add, subtract or skip each answer, without the guard's own arithmetic."""
    random_numbers = random.Random(7)
    for _ in range(300):
        store.patient(
            age=random_numbers.randint(20, 80),
            drugs=[(0, 40)] * random_numbers.randint(0, 1),
            labs=[(1, random_numbers.choice([5.0, 6.0, 7.0]))],
        )
    store.client()
    counter, answered = PrivateCounter(store.path), []
    for _ in range(300):
        low, high = sorted(random_numbers.sample(range(20, 81), 2))
        criteria = [{**DIABETES, "min_age": low, "max_age": high}]
        if random_numbers.random() < 0.5:
            criteria.append(
                random_numbers.choice([METFORMIN, {"type": "lab", "code": "4548-4", "above": 5.5}])
            )
        query = Query.model_validate({"criteria": criteria})
        try:
            counter.count(query)
            answered.append(counter._patients(query))
        except engine.Refused:
            pass
        if len(answered) == 7:
            break
    assert len(answered) == 7
    everyone = {row["patient_id"] for row in store.rows["patients"]}
    cells = Counter(
        tuple(patient in group for group in [everyone, *answered]) for patient in everyone
    )
    for signs in itertools.product((-1, 0, 1), repeat=8):
        left = [
            (sum(sign for sign, inside in zip(signs, cell) if inside), patients)
            for cell, patients in cells.items()
        ]
        if any(signs) and all(total in (0, 1) for total, _ in left):
            assert sum(patients for total, patients in left if total) >= 10


def test_an_earlier_query_cannot_block_the_research_question(store):
    for _ in range(20):
        store.patient(labs=HIGH)
        store.patient()
    store.patient(labs=[(1, 5.75)])
    client, close = store.client(), copy.deepcopy(QUESTION)
    close["criteria"][2]["above"] = 5.8
    assert_refused(client.post("/count", json=close))
    assert client.post("/count", json=QUESTION).json() == {"count": 21}


@pytest.mark.parametrize("dataset, status", [("d1", 403), ("d2", 200)])
def test_history_only_counts_for_the_same_data(store, tmp_path, dataset, status):
    for _ in range(20):
        store.patient()
    for _ in range(12):
        store.patient(age=70)
    assert ask(store.client(), {**DIABETES, "min_age": 60}).status_code == 200
    (tmp_path / "next").mkdir()
    rebuilt = Store(tmp_path / "next", dataset)
    rebuilt.rows = store.rows
    rebuilt.patient(age=65)
    Path(rebuilt.path + ".answered.jsonl").write_text(
        Path(store.path + ".answered.jsonl").read_text()
    )
    assert ask(rebuilt.client(), {**DIABETES, "min_age": 66}).status_code == status


def test_same_query_reworded_is_still_answered(store):
    for _ in range(12):
        store.patient(labs=HIGH)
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
    assert json.loads(saved) == {"dataset": "d1", "query": {"criteria": [DIABETES]}}


@pytest.mark.parametrize(
    "criteria, message",
    [
        ([], "at least 1 item"),
        ([{"type": "patient", "code": "p1"}], "'diagnosis', 'drug' or 'lab'"),
        ([{"type": "lab"}], "field is required"),
        ([{"type": "drug", "code": " "}], "at least 1 character"),
        ([{**DIABETES, "patient_id": "p1"}], "never patient IDs"),
        ([{**DIABETES, "above": 5}], "only work on a lab"),
        ([{"type": "lab", "code": "x", "above": "high"}], "valid number"),
        ([{"type": "lab", "code": "x", "above": 9, "below": 5}], "lower value limit"),
        ([{**DIABETES, "min_age": -1}], "greater than or equal to 0"),
        ([{**DIABETES, "min_age": 50, "max_age": 40}], "min_age is above max_age"),
        ([{**DIABETES, "after": "nothing"}], "no earlier criterion"),
        ([{**DIABETES, "name": "a"}, {**METFORMIN, "name": "a"}], "two criteria are named"),
    ],
)
def test_malformed_queries_are_rejected_clearly(store, criteria, message):
    response = ask(store.client(), *criteria)
    assert response.status_code == 422 and response.json()["error"] == "invalid_query"
    assert message in " ".join(problem["problem"] for problem in response.json()["problems"])


@pytest.mark.parametrize(
    "name, counted",
    [("glipizide / metformin", True), ("metformin / sitagliptin", True), ("metforminol", False)],
)
def test_drug_matches_any_whole_ingredient(store, name, counted):
    for _ in range(12):
        store.patient()
        store.patient(drugs=[])
    store.rows["medications"][0]["generic_name"] = name
    expected = 12 if counted else 11
    assert ask(store.client(), METFORMIN).json() == {"count": expected}


def test_a_brand_name_finds_the_generic_drug(store):
    for _ in range(12):
        store.patient()
        store.patient(drugs=[])
    assert ask(store.client(), {"type": "drug", "code": "Glucophage"}).json() == {"count": 12}


def test_sql_in_a_code_is_only_text(store):
    for _ in range(12):
        store.patient()
    assert_unknown(ask(store.client(), {"type": "drug", "code": "x' OR 1=1 --"}))


def test_too_many_queries_have_to_wait(store, monkeypatch):
    monkeypatch.setattr("clinical.query.api.MAX_PER_VISITOR", 3)
    client = store.client()
    assert [ask(client, DIABETES).status_code for _ in range(4)] == [404, 404, 404, 429]


def test_broken_json_is_named_as_such(store):
    reply = store.client().post(
        "/count", content=b'{"criteria": [', headers={"content-type": "application/json"}
    )
    (problem,) = reply.json()["problems"]
    assert problem["where"] == "the whole query" and "valid JSON" in problem["problem"]


def test_a_refusal_repeats_the_query_in_plain_english(store):
    for _ in range(12):
        store.patient()
    reply = ask(
        store.client(),
        {**METFORMIN, "name": "start", "first": True, "min_age": 18},
        {**DIABETES, "min_age": 40, "max_age": 40},
        {"type": "lab", "code": "4548-4", "above": 7, "at_most": 1234567.5, "after": "start"},
    ).json()
    assert reply["you_asked"] == [
        "1. Drug: metformin, looking only at the first record, at age 18 or older",
        "2. Diagnosis: Diabetes, at age 40",
        "3. Lab result: HbA1c, above 7%, at most 1234567.5%, "
        "on a later day than the first match of number 1",
    ]


def test_an_unknown_name_suggests_only_names_anyone_can_list(store):
    for _ in range(12):
        store.patient()
    store.rows["conditions"].append(
        event("p0", "9", "Diabetes of a rare kind", start_date=DAY0, age_at_start=4)
    )
    client = store.client()
    for asked in ["diabetes", "Diabetis"]:
        reply = ask(client, {"type": "diagnosis", "code": asked})
        assert reply.json()["did_you_mean"] == [{"code": "44054006", "name": "Diabetes"}]
    rare, missing = (ask(client, {"type": "diagnosis", "code": code}).json() for code in ("9", "8"))
    assert {**rare, "message": ""} == {**missing, "message": ""}


def test_the_command_explains_a_refusal_too(store, tmp_path):
    for _ in range(12):
        store.patient()
    store.client()
    for query, words in [
        ({**DIABETES, "max_age": 5}, "at age 5 or younger"),
        ({"type": "x"}, "criterion 1, type"),
    ]:
        file = tmp_path / "query.json"
        file.write_text(json.dumps({"criteria": [query]}))
        done = subprocess.run(
            [sys.executable, "-m", "clinical.query", store.path, str(file)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert done.returncode == 1 and words in done.stderr and "What to try:" in done.stderr
