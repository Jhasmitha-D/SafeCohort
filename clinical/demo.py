"""python -m clinical.demo   Send bad inputs and attacks at the platform, and show each response.

Everything runs on made-up patients in a temporary folder, so it needs no data.
"""

import csv
import tempfile
from pathlib import Path

import duckdb
from pydantic import ValidationError

from .pipeline.sources import TABLES
from .pipeline.privacy import LeakError
from .pipeline.run import build
from .query.engine import PrivateCounter, Refused
from .query.model import Query

METFORMIN = "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"


def patient(number):
    return f"00000000-0000-0000-0000-{number:012d}"


def lab(who, value="6.5", unit="%", date="2015-06-01T09:00:00Z"):
    return [date, who, "4548-4", "Hemoglobin A1c", value, unit, "numeric"]


def write_folder(folder, observations):
    """Forty patients with diabetes on metformin. Patient 0 is the only one aged 90 or over."""
    people = [patient(n) for n in range(40)]
    tables = {
        "patients": [[p, "1920-01-01" if p == people[0] else "1970-01-01", "", "F"] for p in people],
        "conditions": [["2014-01-01", "", p, "44054006", "Diabetes"] for p in people],
        "medications": [["2015-01-01T09:00:00Z", "", p, "860975", METFORMIN] for p in people],
        "observations": [lab(p) for p in people] + observations,
    }
    folder.mkdir()
    for name, rows in tables.items():
        with open(folder / f"{name}.csv", "w", newline="") as f:
            csv.writer(f).writerows([TABLES[name], *rows])


BAD_ROWS = [
    ("HbA1c in mg/dL, a unit it never has", lab(patient(1), "120", "mg/dL")),
    ("HbA1c of 48 labelled %, really mmol/mol", lab(patient(1), "48")),
    ("A test on 30 February", lab(patient(1), date="2015-02-30T09:00:00Z")),
    ("A test before the patient was born", lab(patient(1), date="1950-01-01T09:00:00Z")),
    ("A patient nobody has heard of", lab(patient(999))),
    ("A blank result", lab(patient(1), "")),
    ("The same result sent twice", lab(patient(1))),
    ("HbA1c in mmol/mol, correctly labelled", lab(patient(1), "48", "mmol/mol", "2016-01-01T09:00:00Z")),
]

DIABETES = {"type": "diagnosis", "code": "44054006"}
QUERIES = [
    ("Everyone with diabetes", [DIABETES]),
    ("Only those aged 90 or over (one patient)", [{**DIABETES, "min_age": 90}]),
    ("Everyone under 90, to subtract from the first", [{**DIABETES, "max_age": 89}]),
    ("A rare condition nobody has", [{"type": "diagnosis", "code": "000"}]),
    ("A request for the patient list", [{**DIABETES, "show": "patient_id"}]),
]


def show(what, response):
    print(f"  {what:<48}{response}")


def main():
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        write_folder(temp / "data", [row for _, row in BAD_ROWS])
        build(temp / "data", temp / "store.duckdb", temp / "key")

        print("Bad rows")
        with duckdb.connect(str(temp / "store.duckdb"), read_only=True) as con:
            log = dict(con.execute("SELECT row_number, rule || ': ' || reason FROM rejected_rows").fetchall())
            converted = con.execute("SELECT max(value_num) FROM observations").fetchone()[0]
        for number, (what, _) in enumerate(BAD_ROWS, start=41):
            show(what, f"rejected, {log[number]}" if number in log else f"kept, converted to {converted}%")

        print("\nA real patient ID hidden in a result")
        write_folder(temp / "leaky", [["2015-06-01", patient(1), "1", "Note", patient(2), "", "text"]])
        try:
            build(temp / "leaky", temp / "leaky.duckdb", temp / "key")
        except LeakError as error:
            show("The whole run", f"stopped, {error}")

        print("\nQueries")
        counter = PrivateCounter(temp / "store.duckdb")
        for what, criteria in QUERIES:
            try:
                show(what, counter.count(Query.model_validate({"criteria": criteria})))
            except Refused as refusal:
                show(what, refusal)
            except ValidationError as error:
                show(what, f"Invalid query: {error.errors()[0]['msg']}")
        counter.close()  # Windows can't delete a file that is still open


if __name__ == "__main__":
    main()
