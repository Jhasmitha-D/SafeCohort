"""Bad inputs go in, and each test shows how the pipeline responds."""

import csv
from datetime import date
from pathlib import Path

import duckdb
import pytest

from clinical.pipeline.drugs import generic_name
from clinical.pipeline.privacy import LeakError
from clinical.pipeline.run import build
from clinical.pipeline.sources import TABLES, InputError
from clinical.pipeline.steps import StepError, failed_step
from clinical.query.engine import QUESTION, PrivateCounter
from clinical.query.model import Query

ANN = "aaaaaaaa-0000-0000-0000-000000000001"
BOB = "bbbbbbbb-0000-0000-0000-000000000002"
METFORMIN = "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"
PATIENT_COLUMNS = ["Id", "BIRTHDATE", "DEATHDATE", "SSN", "FIRST", "LAST", "ADDRESS", "GENDER"]


def hba1c(value="6.5", unit="%", date="2015-06-01T10:00:00Z", patient=ANN, kind="numeric"):
    return [date, patient, "4548-4", "Hemoglobin A1c", value, unit, kind]


@pytest.fixture
def run(tmp_path):
    """Write a small data folder, build it and return a connection to the store."""

    def _build_dataset(
        observations=(),
        medications=(),
        conditions=(),
        patients=None,
        name="store",
        extra="",
        own=None,
    ):
        rows = {
            "patients": patients
            or [
                [ANN, "1980-03-15", "", "999-11-2222", "Ann123", "Lee456", "1 Elm Street", "F"],
                [BOB, "1950-01-01", "", "999-33-4444", "Bob123", "Ray456", "2 Oak Street", "M"],
            ],
            "observations": observations,
            "medications": medications,
            "conditions": conditions,
        }
        folder = tmp_path / f"data-{name}"
        folder.mkdir()
        for table, columns in {**TABLES, "patients": PATIENT_COLUMNS}.items():
            with open(folder / f"{table}.csv", "w", newline="") as file:
                csv.writer(file).writerows([columns, *rows[table]])
                file.write(extra if table == "observations" else "")
        _build_dataset.summary = build(folder, tmp_path / f"{name}.duckdb", tmp_path / "key", own)
        return duckdb.connect(str(tmp_path / f"{name}.duckdb"), read_only=True)

    return _build_dataset


def rejected(connection):
    return connection.execute("SELECT row_number, rule FROM rejected_rows ORDER BY ALL").fetchall()


@pytest.mark.parametrize(
    "row, rule",
    [
        (hba1c(unit="mg/dL"), "wrong_unit"),
        (hba1c(unit=""), "wrong_unit"),
        (hba1c(value="48"), "implausible_value"),
        (hba1c(value="high"), "not_a_number"),
        (hba1c(value="nan"), "not_a_number"),
        (hba1c(value=""), "blank_field"),
        (hba1c(date="2015-02-30T10:00:00Z"), "impossible_date"),
        (hba1c(date="01/06/2015"), "ambiguous_date"),
        (hba1c(date="1979-01-01T10:00:00Z"), "before_birth"),
        (hba1c(date="2999-01-01T10:00:00Z"), "future_date"),
        (hba1c(patient="nobody"), "unknown_patient"),
        (hba1c(patient=""), "blank_field"),
    ],
)
def test_bad_lab_rows_are_rejected_with_a_reason(run, row, rule):
    connection = run(observations=[hba1c(), row])
    assert rejected(connection) == [(2, rule)]
    assert connection.execute("SELECT count(*) FROM observations").fetchone() == (1,)


def test_mmol_per_mol_is_converted_to_percent(run):
    connection = run(observations=[hba1c(value="48", unit="mmol/mol")])
    assert connection.execute("SELECT value_num, unit FROM observations").fetchone() == (6.543, "%")


def test_repeated_rows_are_kept_once(run):
    connection = run(observations=[hba1c(), hba1c(), hba1c(value="7.0")])
    assert rejected(connection) == [(2, "repeated_row")]


def test_an_unreadable_line_is_logged_and_later_row_numbers_still_match(run):
    extra = ",".join(hba1c()) + ",extra,cells\r\n" + ",".join(hba1c(value="bad")) + "\r\n"
    assert rejected(run(observations=[hba1c()], extra=extra)) == [
        (2, "unreadable_row"),
        (3, "not_a_number"),
    ]


def test_a_stop_before_the_start_is_blanked_but_the_start_is_kept(run):
    connection = run(
        medications=[["2015-05-07T00:00:00Z", "2015-05-01T00:00:00Z", ANN, "1", METFORMIN]]
    )
    assert connection.execute("SELECT generic_name, stop_date FROM medications").fetchone() == (
        "metformin",
        None,
    )


@pytest.mark.parametrize("day, age", [("1998-03-14", 17), ("1998-03-15", 18)])
def test_age_uses_the_original_dates(run, day, age):
    connection = run(medications=[[f"{day}T23:59:59Z", "", ANN, "1", METFORMIN]])
    assert connection.execute("SELECT age_at_start FROM medications").fetchone() == (age,)


def test_all_of_a_patients_dates_move_together_and_ids_are_stable(run):
    events = dict(
        conditions=[["2015-01-01", "", ANN, "44054006", "Diabetes"]],
        medications=[["2015-02-01T00:00:00Z", "", ANN, "1", METFORMIN]],
        observations=[hba1c(date="2015-03-01T00:00:00Z")],
    )
    query = """
        SELECT
            patient_id,
            conditions.start_date,
            medications.start_date - conditions.start_date,
            obs_date - medications.start_date
        FROM conditions
        JOIN medications USING (patient_id)
        JOIN observations USING (patient_id)
    """
    first = run(**events).execute(query).fetchone()
    again = run(**events, name="again").execute(query).fetchone()
    assert first == again
    assert first[2:] == (31, 28)
    assert str(first[1]) != "2015-01-01"


def note(text, code="1"):
    return ["2015-06-01", ANN, code, "Note", text, "", "text"]


@pytest.mark.parametrize(
    "secret",
    [
        ANN,
        "999-11-2222",
        "seen by Ann123",
        "lives at 1 Elm Street",
        "seen Gonzalez today",
        "Gonzalez's scan",
        "born 1980-03-15",
        "born 3/15/1980",
        "born 15 March 1980",
        "call 617-555-0123",
        "call (617) 555 0123",
        "ann@example.org",
        "gonzalez seen",
        "Mr.González",
        "+91 98765 43210",
        "98765 43210",
        "9876543210",
        "999112222",
    ],
)
def test_identifying_text_is_removed_and_the_rest_of_the_run_goes_on(run, secret):
    connection = run(
        observations=[note(secret), hba1c()],
        patients=[
            [ANN, "1980-03-15", "", "999-11-2222", "Ann123", "González", "1 Elm Street", "F"]
        ],
    )
    assert connection.execute(
        "SELECT value_text, value_num FROM observations ORDER BY code"
    ).fetchall() == [("[removed]", None), (None, 6.5)]
    assert connection.execute(
        "SELECT row_count FROM rule_counts WHERE rule = 'identifying_value'"
    ).fetchone() == (1,)


@pytest.mark.parametrize(
    "text",
    [
        "O'Brien-Smith seen",
        "obrien smith seen",
        "OBrienSmith seen",
        "Smith called",
        "Dr. O’Brien",
        "O'Brien's son",
        "O’Brien’s son",
        "Smith's son",
    ],
)
def test_a_name_is_found_however_it_is_written(run, text):
    connection = run(
        observations=[note(text)],
        patients=[[ANN, "1980-03-15", "", "", "Ann", "O'Brien-Smith", "1 Elm Street", "F"]],
    )
    assert connection.execute("SELECT value_text FROM observations").fetchone() == ("[removed]",)


def test_everyday_words_are_not_taken_for_names(run):
    connection = run(
        observations=[note("Normal"), note("Never smoker", "2")],
        patients=[[ANN, "1980-03-15", "", "", "Ann123", "Normal", "1 Elm Street", "F"]],
    )
    assert connection.execute("SELECT value_text FROM observations ORDER BY code").fetchall() == [
        ("Normal",),
        ("Never smoker",),
    ]


def test_a_code_that_names_someone_is_rejected(run):
    assert rejected(run(observations=[note("fine", code="Ray456")])) == [(1, "identifying_code")]


def test_the_last_check_stops_the_run_if_removal_missed_something(run, tmp_path, monkeypatch):
    monkeypatch.setattr("clinical.pipeline.run.remove_identifying", lambda connection, known: None)
    with pytest.raises(LeakError) as error:
        run(observations=[note("seen by Ann123")])
    assert "Ann123" not in str(error.value)
    assert not (tmp_path / "store.duckdb").exists()


def test_names_addresses_and_id_numbers_become_stable_made_up_ids(run):
    same = [
        ["1", "1980-01-01", "", "999-11-2222", "Ann", "Lee", "1 Elm Street", "F"],
        ["2", "1980-01-01", "", "999-33-4444", "Bob", "Lee", " 1 ELM street", "M"],
    ]
    query = "SELECT name_id, address_id, ssn_id, patient_id FROM patients ORDER BY gender"
    first, again = (
        run(patients=same, name=name).execute(query).fetchall() for name in ("store", "again")
    )
    assert first == again
    (ann, bob) = first
    assert ann[1] == bob[1] and ann[0] != bob[0] and ann[2] != bob[2]
    assert len({*ann, *bob}) == 7


@pytest.mark.parametrize(
    "written, read",
    [
        ("2015/06/01", "2015-06-01"),
        ("20150601", "2015-06-01"),
        ("1 Jun 2015", "2015-06-01"),
        ("01-Jun-2015", "2015-06-01"),
        ("June 1, 2015 10:30", "2015-06-01"),
        ("13/06/2015", "2015-06-13"),
        ("06/13/2015 9:05 AM", "2015-06-13"),
        ("06.06.2015", "2015-06-06"),
        ("1/6/15", None),
        ("soon", None),
    ],
)
def test_dates_are_read_in_other_formats(run, written, read):
    connection = run(observations=[hba1c(date=written), hba1c(date="2015-01-01", value="7")])
    days = connection.execute(
        "SELECT max(obs_date) - min(obs_date), count(*) FROM observations"
    ).fetchone()
    assert days == (
        (date.fromisoformat(read) - date(2015, 1, 1)).days if read else 0,
        2 if read else 1,
    )


@pytest.mark.parametrize(
    "others, day",
    [
        (["25/12/2015"], date(2015, 4, 3)),
        (["12/25/2015"], date(2015, 3, 4)),
        (["25/12/2015", "12/25/2015"], None),
        ([], None),
    ],
)
def test_an_unclear_date_is_only_read_when_the_file_settles_it(run, others, day):
    connection = run(
        observations=[
            hba1c(date="2015-01-01", value="7"),
            hba1c(date="03/04/2015", value="8"),
            *(hba1c(date=other) for other in others),
        ]
    )
    gap = connection.execute(
        """
        SELECT max(obs_date) FILTER (value_num = 8) - max(obs_date) FILTER (value_num = 7)
        FROM observations
        """
    ).fetchone()[0]
    assert gap == (day and (day - date(2015, 1, 1)).days)
    assert rejected(connection) == ([] if day else [(2, "ambiguous_date")])


@pytest.mark.parametrize("kind", ["", "text", "Numeric "])
def test_a_number_with_the_wrong_type_is_still_a_number(run, kind):
    connection = run(observations=[hba1c(kind=kind), note("Never smoker")])
    assert connection.execute(
        "SELECT value_num, value_text FROM observations ORDER BY code"
    ).fetchall() == [(None, "Never smoker"), (6.5, None)]


@pytest.mark.parametrize(
    "code, value, unit", [("2339-0", "-500", "mg/dL"), ("39156-5", "9999", "kg/m2")]
)
def test_unbelievable_results_are_rejected(run, code, value, unit):
    row = ["2015-06-01", ANN, code, "Test", value, unit, "numeric"]
    assert rejected(run(observations=[row])) == [(1, "implausible_value")]


def test_every_gap_between_dates_is_kept_also_after_90(run):
    old = [[ANN, "1900-01-01", "", "", "Ann1", "Lee2", "1 Elm Street", "F"]]
    days = [date(1985, 1, 1), date(1990, 6, 1), date(1999, 1, 1), date(2010, 1, 1)]
    connection = run(
        patients=old,
        observations=[hba1c(date=str(day)) for day in days],
        conditions=[["1991-01-01", "2005-05-05", ANN, "1", "Cough"]],
    )
    shown = connection.execute(
        "SELECT obs_date, age_at_obs FROM observations ORDER BY obs_date"
    ).fetchall()
    start, stop = connection.execute("SELECT start_date, stop_date FROM conditions").fetchone()
    shift = days[0] - shown[0][0]
    assert 1 <= shift.days <= 365
    assert [day + shift for day, _ in shown] == days
    assert (start + shift, stop + shift) == (date(1991, 1, 1), date(2005, 5, 5))
    assert [age for _, age in shown] == [85, 90, 90, 90]


def test_a_patient_with_two_birth_dates_is_rejected_and_warned_about(run):
    rows = [
        [ANN, "1980-03-15", "", "", "Ann", "Lee", "1 Elm Street", "F"],
        [ANN, "1999-03-15", "", "", "Ann", "Lee", "1 Elm Street", "F"],
        [BOB, "1950-01-01", "", "", "Bob", "Ray", "2 Oak Street", "M"],
        [BOB, "1950-01-01", "", "", "Bob", "Ray", "9 New Street", "M"],
    ]
    connection = run(patients=rows, observations=[hba1c()])
    assert rejected(connection) == [
        (1, "conflicting_patient"),
        (1, "unknown_patient"),
        (2, "conflicting_patient"),
        (4, "repeated_patient"),
    ]
    assert connection.execute(
        "SELECT repeated, lost FROM input_files WHERE source_file = 'patients.csv'"
    ).fetchone() == (1, 2)


def test_codes_saved_by_a_spreadsheet_are_tidied(run):
    connection = run(conditions=[["2015-01-01", "", ANN, "44054006.0", "Diabetes"]])
    assert connection.execute("SELECT code FROM conditions").fetchone() == ("44054006",)


def test_every_rule_is_listed_even_when_it_found_nothing(run):
    counts = dict(
        run().execute("SELECT rule, sum(row_count) FROM rule_counts GROUP BY rule").fetchall()
    )
    assert counts["unknown_patient"] == counts["ambiguous_date"] == counts["stray_quote"] == 0


def test_the_same_data_keeps_its_name(run):
    def name(**rows):
        return run(**rows).execute("SELECT dataset_id FROM dataset").fetchone()[0]

    first = name(observations=[hba1c(), hba1c(value="7")])
    assert name(observations=[hba1c(value="7"), hba1c()], name="b") == first
    assert name(observations=[hba1c()], name="c") != first


def test_the_rejection_log_holds_no_raw_values(run):
    connection = run(observations=[hba1c(patient="Ann123"), hba1c(value="Ann123")])
    assert "Ann123" not in str(connection.execute("SELECT * FROM rejected_rows").fetchall())


def test_a_missing_file_is_explained(tmp_path):
    with pytest.raises(InputError, match="no patient data"):
        build(tmp_path, tmp_path / "store.duckdb", tmp_path / "key")


@pytest.mark.parametrize(
    "text, generic",
    [
        (METFORMIN, "metformin"),
        (
            "Acetaminophen 325 MG / oxyCODONE Hydrochloride 5 MG Oral Tablet",
            "acetaminophen / oxycodone",
        ),
        ("Acetaminophen/Hydrocodone", "acetaminophen / hydrocodone"),
        ("Insulin Lispro 100 UNT/ML Injectable Solution [Humalog]", "insulin lispro"),
        ("Mirena 52 MG Intrauterine System", "levonorgestrel"),
        ("Glucophage 500 MG Oral Tablet", "metformin"),
        ("Potassium chloride 20 MEQ Tablet", "potassium chloride"),
        ("Metformin HCl 500 MG", "metformin"),
        ("metformin hcl er 500 MG Oral Tablet", "metformin"),
        ("ferrous sulfate 325 MG Oral Tablet", "ferrous sulfate"),
    ],
)
def test_generic_names(text, generic):
    assert generic_name(text) == generic


def test_risk_counts_patients_nobody_else_matches(run):
    people = [
        [
            f"{number}",
            "1980-01-01",
            "",
            "",
            f"First{number}",
            f"Last{number}",
            f"{number} Elm Road",
            sex,
        ]
        for number, sex in enumerate("FFM")
    ]
    risk = (
        run(patients=people)
        .execute("SELECT patients, unique_patients FROM privacy_risk")
        .fetchall()
    )
    assert risk == [(3, None)] * 3


@pytest.mark.skipif(not Path("/proc").exists(), reason="needs a folder nobody can write to")
def test_a_store_that_cannot_be_written_gets_a_clear_message(dataset, tmp_path):
    with pytest.raises(StepError, match="can be written to") as caught:
        build(dataset, "/proc/clinical.duckdb", tmp_path / "key")
    assert failed_step(caught.value) == "opening the store"


def test_the_demo_runs(capsys, dataset):
    from clinical.demo import main

    main(dataset)
    shown = capsys.readouterr().out
    assert (
        shown.count("rejected,") == 9
        and shown.count("(1 row)") == 5
        and shown.count("Refused") >= 2
    )
    assert "  15, with 14 bad rows" in shown


def test_the_page_and_quality_totals_are_served(run, tmp_path):
    from fastapi.testclient import TestClient

    from clinical.query.api import create_app

    run(observations=[hba1c(), hba1c()]).close()
    client = TestClient(create_app(str(tmp_path / "store.duckdb")))
    assert "SafeCohort" in client.get("/").text
    assert ["observations.csv", "repeated_row", "removed", 1] in client.get("/quality").json()[
        "rules"
    ]


def pills(*drugs):
    return [
        [f"2015-05-{day:02}", "", ANN, code, text]
        for day, (code, text) in enumerate(drugs, start=1)
    ]


def names_of(connection):
    return [
        name
        for (name,) in connection.execute(
            "SELECT generic_name FROM medications ORDER BY description"
        ).fetchall()
    ]


def test_a_new_name_is_confirmed_by_its_drug_code_or_listed(run):
    connection = run(
        medications=pills(
            ("860975", METFORMIN),
            ("860975", "Metabrand 500 MG Oral Tablet"),
            ("99", "Zedbrand 5 MG Oral Tablet"),
        )
    )
    assert names_of(connection) == ["metformin", "metformin", "zedbrand"]
    assert connection.execute(
        "SELECT code, generic_name, row_count FROM unconfirmed_drugs"
    ).fetchall() == [("99", "zedbrand", 1)]


def test_a_code_used_for_two_drugs_confirms_nothing(run):
    connection = run(
        medications=pills(
            ("1", METFORMIN), ("1", "Aspirin 81 MG Oral Tablet"), ("1", "Zedbrand 5 MG")
        )
    )
    assert names_of(connection)[-1] == "zedbrand"


@pytest.mark.parametrize(
    "entry, name, refused",
    [
        ("Zedbrand,Metformin", "metformin", None),
        ("zedbrand,metformn", "zedbrand", "not a known ingredient"),
        ("zedbrand,newdrug\nnewdrug,newdrug", "newdrug", None),
        ("metabrand,aspirin", "zedbrand", "the drug code says metformin"),
    ],
)
def test_the_users_own_list_is_checked(run, tmp_path, entry, name, refused):
    (tmp_path / "own.csv").write_text(f"name,ingredient\n{entry}\n")
    connection = run(
        own=tmp_path / "own.csv",
        medications=pills(
            ("860975", METFORMIN),
            ("860975", "Metabrand 500 MG Oral Tablet"),
            ("99", "Zedbrand 5 MG Oral Tablet"),
        ),
    )
    assert names_of(connection) == ["metformin", "metformin", name]
    reasons = [why for _, _, why in run.summary["refused_drug_names"]]
    assert len(reasons) == bool(refused) and (not refused or refused in reasons[0])


def test_a_store_in_use_is_explained_before_the_build_starts(run, tmp_path, monkeypatch):
    run(observations=[hba1c()]).close()

    def denied(*_):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr("pathlib.Path.replace", denied)
    monkeypatch.setattr(
        "clinical.pipeline.run.load_raw", lambda *_: pytest.fail("the build started")
    )
    with pytest.raises(PermissionError, match="Stop the running query server"):
        build(tmp_path / "data-store", tmp_path / "store.duckdb", tmp_path / "key")
    assert (tmp_path / "store.duckdb").exists()


def test_an_unconfirmed_name_for_the_questions_drug_is_warned_about(run):
    run(medications=pills(("77", "Metforminol compound 5 MG"), ("99", "Zedbrand 5 MG Oral Tablet")))
    assert run.summary["unconfirmed_for_answer"] == 1


@pytest.mark.parametrize(
    "doubtful, others, expected",
    [
        ("conflict", 20, "sensitive"),
        ("after death", 20, "sensitive"),
        ("converted", 20, "sensitive"),
        ("conflict", 0, "sensitive"),
        ("nothing", 20, "holds"),
        ("nine conflicts", 20, "holds"),
        ("nothing", -1, None),
    ],
)
def test_the_answer_says_whether_it_depends_on_cleaning(run, tmp_path, doubtful, others, expected):
    people = [f"{number:08d}-0000-0000-0000-000000000000" for number in range(20 + others)]
    people, everyone = (people[10:], people)
    doubted = {"nothing": 0, "nine conflicts": 9}.get(doubtful, 10)
    labs = []
    for number, person in enumerate(people):
        kind = doubtful if number < doubted else "nothing"
        value, unit = ("60", "mmol/mol") if kind == "converted" else ("7.5", "%")
        labs.append(hba1c(value=value, unit=unit, patient=person))
        if "conflict" in kind:
            labs.append(hba1c(value="5.0", patient=person))
    connection = run(
        patients=[
            [
                person,
                "1960-01-01",
                "2015-01-01" if doubtful == "after death" and person in people[:10] else "",
                f"999-22-{number:04d}",
                "Ann",
                "Lee",
                f"{number} Elm Street",
                "F",
            ]
            for number, person in enumerate(everyone)
        ],
        observations=labs,
        medications=[["2014-01-01", "", person, "m1", METFORMIN] for person in people],
        conditions=[["2013-01-01", "", person, "44054006", "Diabetes"] for person in people],
    )
    assert run.summary["answer_check"] == expected
    assert connection.execute("SELECT label FROM answer_check").fetchall() == (
        [(expected,)] if expected else []
    )
    if expected:
        question = Query.model_validate_json(QUESTION.read_text())
        counter = PrivateCounter(tmp_path / "store.duckdb", tmp_path / "history")
        assert (
            counter.count(question) == len(people)
            and counter.cleaning_check(question)["result"] == expected
        )
        diabetes = Query.model_validate({"criteria": [{"type": "diagnosis", "code": "44054006"}]})
        assert counter.cleaning_check(diabetes) is None


def test_each_step_is_named_and_a_failure_says_where_it_happened(run, tmp_path, monkeypatch):
    run(observations=[hba1c()]).close()
    lines = []
    build(tmp_path / "data-store", tmp_path / "store.duckdb", tmp_path / "key", say=lines.append)
    assert "1. reading the files" in lines[0] and "3 rows" in lines[0]
    assert "searching the store for leaks" in lines[-1]

    before = (tmp_path / "store.duckdb").read_bytes()
    monkeypatch.setattr(
        "clinical.pipeline.run.clean_labs",
        lambda connection: connection.execute("SELECT 'Ann Lee, 1 Elm Street'::DATE"),
    )
    with pytest.raises(StepError) as failure:
        build(tmp_path / "data-store", tmp_path / "store.duckdb", tmp_path / "key")
    assert failed_step(failure.value) == "cleaning the lab results"
    assert "Elm" not in str(failure.value) and "ConversionException" in str(failure.value)
    assert (tmp_path / "store.duckdb").read_bytes() == before
