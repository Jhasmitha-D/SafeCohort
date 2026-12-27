"""Bad inputs go in, and each test shows how the pipeline responds."""

import csv

import duckdb
import pytest

from clinical.pipeline.drugs import generic_name
from clinical.pipeline.privacy import LeakError
from clinical.pipeline.run import build
from clinical.pipeline.sources import TABLES, InputError

ANN = "aaaaaaaa-0000-0000-0000-000000000001"
BOB = "bbbbbbbb-0000-0000-0000-000000000002"
METFORMIN = "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"
PATIENT_COLUMNS = ["Id", "BIRTHDATE", "DEATHDATE", "SSN", "FIRST", "LAST", "ADDRESS", "GENDER"]


def hba1c(value="6.5", unit="%", date="2015-06-01T10:00:00Z", patient=ANN, kind="numeric"):
    return [date, patient, "4548-4", "Hemoglobin A1c", value, unit, kind]


@pytest.fixture
def run(tmp_path):
    """Write a small data folder, build it and return a connection to the store."""

    def _run(observations=(), medications=(), conditions=(), patients=None, name="store", extra=""):
        rows = {
            "patients": patients or [
                [ANN, "1980-03-15", "", "999-11-2222", "Ann123", "Lee456", "1 Elm Street", "F"],
                [BOB, "1950-01-01", "", "999-33-4444", "Bob123", "Ray456", "2 Oak Street", "M"],
            ],
            "observations": observations, "medications": medications, "conditions": conditions,
        }
        folder = tmp_path / f"data-{name}"
        folder.mkdir()
        for table, columns in {**TABLES, "patients": PATIENT_COLUMNS}.items():
            with open(folder / f"{table}.csv", "w", newline="") as f:
                csv.writer(f).writerows([columns, *rows[table]])
                f.write(extra if table == "observations" else "")
        build(folder, tmp_path / f"{name}.duckdb", tmp_path / "key")
        return duckdb.connect(str(tmp_path / f"{name}.duckdb"), read_only=True)

    return _run


def rejected(con):
    return con.execute("SELECT row_number, rule FROM rejected_rows ORDER BY ALL").fetchall()


@pytest.mark.parametrize("row, rule", [
    (hba1c(unit="mg/dL"), "wrong_unit"),
    (hba1c(unit=""), "wrong_unit"),
    (hba1c(value="48"), "implausible_value"),  # a mmol/mol result labelled %
    (hba1c(value="high"), "not_a_number"),
    (hba1c(value="nan"), "not_a_number"),
    (hba1c(value=""), "blank_field"),
    (hba1c(date="2015-02-30T10:00:00Z"), "impossible_date"),
    (hba1c(date="01/06/2015"), "impossible_date"),
    (hba1c(date="1979-01-01T10:00:00Z"), "before_birth"),
    (hba1c(date="2999-01-01T10:00:00Z"), "future_date"),
    (hba1c(patient="nobody"), "unknown_patient"),
    (hba1c(patient=""), "blank_field"),
])
def test_bad_lab_rows_are_rejected_with_a_reason(run, row, rule):
    con = run(observations=[hba1c(), row])
    assert rejected(con) == [(2, rule)]
    assert con.execute("SELECT count(*) FROM observations").fetchone() == (1,)


def test_mmol_per_mol_is_converted_to_percent(run):
    con = run(observations=[hba1c(value="48", unit="mmol/mol")])
    assert con.execute("SELECT value_num, unit FROM observations").fetchone() == (6.543, "%")


def test_repeated_rows_are_kept_once(run):
    con = run(observations=[hba1c(), hba1c(), hba1c(value="7.0")])
    assert rejected(con) == [(2, "repeated_row")]


def test_an_unreadable_line_is_logged_and_later_row_numbers_still_match(run):
    extra = ",".join(hba1c()) + ",extra,cells\r\n" + ",".join(hba1c(value="bad")) + "\r\n"
    assert rejected(run(observations=[hba1c()], extra=extra)) == [
        (2, "unreadable_row"), (3, "not_a_number")]


def test_a_stop_before_the_start_is_blanked_but_the_start_is_kept(run):
    con = run(medications=[["2015-05-07T00:00:00Z", "2015-05-01T00:00:00Z", ANN, "1", METFORMIN]])
    assert con.execute("SELECT generic_name, stop_date FROM medications").fetchone() == ("metformin", None)


@pytest.mark.parametrize("day, age", [("1998-03-14", 17), ("1998-03-15", 18)])
def test_age_uses_the_original_dates(run, day, age):
    con = run(medications=[[f"{day}T23:59:59Z", "", ANN, "1", METFORMIN]])
    assert con.execute("SELECT age_at_start FROM medications").fetchone() == (age,)


def test_all_of_a_patients_dates_move_together_and_ids_are_stable(run):
    events = dict(conditions=[["2015-01-01", "", ANN, "44054006", "Diabetes"]],
                  medications=[["2015-02-01T00:00:00Z", "", ANN, "1", METFORMIN]],
                  observations=[hba1c(date="2015-03-01T00:00:00Z")])
    query = """SELECT patient_id, c.start_date, m.start_date - c.start_date, obs_date - m.start_date
               FROM conditions c JOIN medications m USING (patient_id) JOIN observations USING (patient_id)"""
    first = run(**events).execute(query).fetchone()
    again = run(**events, name="again").execute(query).fetchone()
    assert first == again
    assert first[2:] == (31, 28)
    assert str(first[1]) != "2015-01-01"


@pytest.mark.parametrize("secret", [ANN, "999-11-2222", "seen by Ann123", "lives at 1 Elm Street"])
def test_the_run_stops_if_identifying_text_would_get_out(run, tmp_path, secret):
    with pytest.raises(LeakError) as error:
        run(observations=[["2015-06-01", ANN, "1", "Note", secret, "", "text"]])
    assert secret not in str(error.value)
    assert not (tmp_path / "store.duckdb").exists()


def test_the_rejection_log_holds_no_raw_values(run):
    con = run(observations=[hba1c(patient="Ann123"), hba1c(value="Ann123")])
    assert "Ann123" not in str(con.execute("SELECT * FROM rejected_rows").fetchall())


def test_a_missing_file_is_explained(tmp_path):
    with pytest.raises(InputError, match="no patient data"):
        build(tmp_path, tmp_path / "store.duckdb", tmp_path / "key")


@pytest.mark.parametrize("text, generic", [
    (METFORMIN, "metformin"),
    ("Acetaminophen 325 MG / oxyCODONE Hydrochloride 5 MG Oral Tablet", "acetaminophen / oxycodone"),
    ("Acetaminophen/Hydrocodone", "acetaminophen / hydrocodone"),
    ("Insulin Lispro 100 UNT/ML Injectable Solution [Humalog]", "insulin lispro"),
    ("Mirena 52 MG Intrauterine System", "levonorgestrel"),
    ("ferrous sulfate 325 MG Oral Tablet", "ferrous sulfate"),
])
def test_generic_names(text, generic):
    assert generic_name(text) == generic


def test_risk_counts_patients_nobody_else_matches(run):
    people = [[f"{n}", "1980-01-01", "", "", f"First{n}", f"Last{n}", f"{n} Elm Road", sex]
              for n, sex in enumerate("FFM")]
    risk = run(patients=people).execute("SELECT patients, unique_patients FROM privacy_risk").fetchall()
    assert risk == [(3, 1)] * 3


def test_the_demo_runs(capsys):
    from clinical.demo import main
    main()
    shown = capsys.readouterr().out
    assert shown.count("rejected,") == 7 and shown.count("Refused") == 3 and "stopped," in shown


def test_the_page_and_quality_totals_are_served(run, tmp_path):
    from fastapi.testclient import TestClient
    from clinical.query.api import create_app
    run(observations=[hba1c(), hba1c()]).close()
    client = TestClient(create_app(str(tmp_path / "store.duckdb")))
    assert "SafeCohort" in client.get("/").text
    assert ["observations.csv", "repeated_row", "removed", 1] in client.get("/quality").json()["rules"]
