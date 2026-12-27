"""The same patients in every layout people send, and rows broken in the ways files really break."""

import zipfile

import duckdb
import pytest

from clinical.pipeline.lines import check
from clinical.pipeline.run import build
from clinical.pipeline.sources import InputError

PATIENTS = "Id,BIRTHDATE,DEATHDATE,GENDER\np1,1980-01-01,,F\np2,1950-01-01,,M\n"
CONDITIONS = "START,STOP,PATIENT,CODE,DESCRIPTION\n2014-01-01,,p1,44054006,Diabetes\n"
MEDICATIONS = (
    "START,STOP,PATIENT,CODE,DESCRIPTION,DISPENSES\n"
    "2015-01-01T00:00:00Z,,p1,860975,Metformin 500 MG Oral Tablet,1\n"
)
LABS = (
    "DATE,PATIENT,CODE,DESCRIPTION,VALUE,UNITS,TYPE\n"
    "2016-01-01T00:00:00Z,p1,4548-4,HbA1c,6.5,%,numeric\n"
)
FOUR = {
    "patients.csv": PATIENTS,
    "conditions.csv": CONDITIONS,
    "medications.csv": MEDICATIONS,
    "observations.csv": LABS,
}
STACKED = """Id,BIRTHDATE,DEATHDATE,GENDER,START,STOP,PATIENT,CODE,DESCRIPTION,DISPENSES,\
DATE,VALUE,UNITS,TYPE
p1,1980-01-01,,F,,,,,,,,,,
p2,1950-01-01,,M,,,,,,,,,,
,,,,2014-01-01,,p1,44054006,Diabetes,,,,,
,,,,2015-01-01,,p1,860975,Metformin 500 MG Oral Tablet,1,,,,
,,,,,,p1,4548-4,HbA1c,,2016-01-01,6.5,%,numeric
"""
REPEATED_DETAILS = """Patient ID;Date of birth;DEATHDATE;Sex;START;STOP;CODE;DESCRIPTION;DISPENSES;\
DATE;VALUE;Unit;TYPE
p1;1980-01-01;;F;2014-01-01;;44054006;Diabetes;;;;;
p1;1980-01-01;;F;2015-01-01;;860975;Metformin 500 MG Oral Tablet;1;;;;
p1;1980-01-01;;F;;;4548-4;HbA1c;;2016-01-01;6.5;%;numeric
p2;1950-01-01;;M;2014-01-01;;1;Cold;;;;;
"""
LABELLED = """Table,Id,BIRTHDATE,DEATHDATE,GENDER,START,STOP,PATIENT,CODE,DESCRIPTION,\
DATE,VALUE,UNITS,TYPE
patients,p1,1980-01-01,,F,,,,,,,,,
patients,p2,1950-01-01,,M,,,,,,,,,
conditions,,,,,2014-01-01,,p1,44054006,Diabetes,,,,
medications,,,,,2015-01-01,,p1,860975,Metformin 500 MG Oral Tablet,,,,
observations,,,,,,,p1,4548-4,HbA1c,2016-01-01,6.5,%,numeric
"""


@pytest.fixture
def run(tmp_path):
    def _build_dataset(files, zipped=False):
        folder = tmp_path / "data"
        folder.mkdir()
        for name, text in files.items():
            (folder / name).write_bytes(text if isinstance(text, bytes) else text.encode())
        data = folder
        if zipped:
            data = tmp_path / "data.zip"
            with zipfile.ZipFile(data, "w") as archive:
                for name in files:
                    archive.write(folder / name, f"inner/{name}")
        summary = build(data, tmp_path / "store.duckdb", tmp_path / "key")
        return duckdb.connect(str(tmp_path / "store.duckdb"), read_only=True), summary

    return _build_dataset


def contents(connection):
    return connection.execute(
        """
        SELECT
            (SELECT count(*) FROM patients),
            (SELECT count(*) FROM conditions WHERE code = '44054006'),
            (SELECT count(*) FROM medications WHERE generic_name = 'metformin'),
            (SELECT count(*) FROM observations WHERE value_num = 6.5 AND unit = '%')
        """
    ).fetchone()


@pytest.mark.parametrize(
    "files",
    [
        FOUR,
        {"a.csv": PATIENTS, "my conditions.csv": CONDITIONS, "b.csv": MEDICATIONS, "c.CSV": LABS},
        {
            "patients_1.csv": PATIENTS[:52],
            "patients_2.csv": PATIENTS[:30] + "p2,1950-01-01,,M\n",
            **{name: rows for name, rows in FOUR.items() if name != "patients.csv"},
        },
        {"everything.csv": STACKED},
        {"everything.csv": REPEATED_DETAILS},
        {"everything.csv": LABELLED},
        {"everything.csv": STACKED.encode("utf-16")},
    ],
)
@pytest.mark.parametrize("zipped", [False, True])
def test_every_layout_gives_the_same_store(run, files, zipped):
    assert contents(run(files, zipped)[0]) == (2, 1, 1, 1)


def test_files_that_are_not_needed_are_named_with_a_reason(run):
    connection, summary = run({**FOUR, "allergies.csv": CONDITIONS, "notes.csv": "a,b\n1,2\n"})
    assert contents(connection) == (2, 1, 1, 1)
    assert [name for name, _ in summary["skipped"]] == ["allergies.csv", "notes.csv"]


def test_a_file_that_could_be_two_things_is_not_guessed(run):
    files = {name: rows for name, rows in FOUR.items() if name != "conditions.csv"}
    with pytest.raises(InputError, match="data.csv could hold diagnoses or prescriptions"):
        run({**files, "data.csv": CONDITIONS})


def test_a_row_that_fits_no_table_is_rejected(run):
    connection, _ = run({"everything.csv": STACKED + "," * 13 + "numeric\n"})
    assert connection.execute("SELECT row_number, rule FROM rejected_rows").fetchall() == [
        (6, "unknown_record")
    ]


@pytest.mark.parametrize(
    "line, cells, rule",
    [
        (b'1,"broken', "1,broken", "stray_quote"),
        (b'1,5" tall', '1,"5"" tall"', None),
        (b"1,caf\xe9", "1,café", "odd_character"),
        (b"1,a\0b", "1,ab", "odd_character"),
        (b"1,a,,", "1,a", "extra_blank_cells"),
        (b'1,"two\nlines"', '1,"two\nlines"', None),
        (b"1,a\r", "1,a", None),
        (b'1,"a,b', None, None),
        (b"1", None, None),
        (b"1,a,b", None, None),
    ],
)
def test_clear_mistakes_are_repaired_and_unclear_rows_rejected(tmp_path, line, cells, rule):
    (tmp_path / "in.csv").write_bytes(b"x,y\n0,first\n" + line + b"\n9,last\n")
    result = check(tmp_path / "in.csv", tmp_path / "out.csv", ",", 2)
    last = 4 if cells and "\n" in cells else 3
    middle = f"2,{cells}\n" if cells else ""
    assert (tmp_path / "out.csv").read_text(
        encoding="utf-8"
    ) == f"1,0,first\n{middle}{last},9,last\n"
    assert result.bad == ([] if cells else [2])
    assert dict(result.repaired) == ({rule: 1} if rule else {})


def test_the_loss_report_adds_up_and_warns_about_the_answer(run):
    connection, summary = run(
        {**FOUR, "conditions.csv": CONDITIONS + CONDITIONS.split("\n")[1] + "\nbroken\n"}
    )
    assert [row for row in summary["files"] if row[0] == "conditions.csv"] == [
        ("conditions.csv", 3, 0, 1, 1)
    ]
    assert summary["lost_from_answer"] == 1
