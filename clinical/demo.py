"""python -m clinical.demo [DATA]   Add bad rows to the dataset, then show the answer and each response.

The bad rows are made from a row of the dataset itself and live in a temporary folder. The dataset
isn't changed. Without DATA, the generated sample is used.
"""

import argparse
import csv
import tempfile
from pathlib import Path

import duckdb
from pydantic import ValidationError

from .pipeline.lines import read_lines
from .pipeline.run import build
from .pipeline.sources import TABLES, find_sources
from .query import messages
from .query.engine import QUESTION, PrivateCounter, Refused, UnknownTerm
from .query.model import Query
from .sample import write_sample

HBA1C = "4548-4"
DIABETES = {"type": "diagnosis", "code": "44054006"}
FIRST = {**DIABETES, "first": True}
QUERIES = [
    ("Attack in 3 steps: everyone with diabetes", [DIABETES]),
    ("  of those, first recorded by age 49", [{**FIRST, "max_age": 49}]),
    ("  and from age 51, which leaves only age 50", [{**FIRST, "min_age": 51}]),
    ("Attack: narrow it to diabetes by age 5", [{**DIABETES, "max_age": 5}]),
    ("A code that is rare or doesn't exist", [{"type": "diagnosis", "code": "000"}]),
    ("Attack: ask for the patient IDs too", [{**DIABETES, "show": "patient_id"}]),
]


def high_hba1c(data, temp):
    """One HbA1c row above 5.7% from the dataset. A second high result that day can't change the answer."""
    for source in find_sources([data], temp)[0]:
        if "VALUE" in source.header:
            lines = (line.decode() for line, _ in read_lines(source.path))
            next(lines)
            for cells in csv.reader(lines, delimiter=source.delimiter):
                row = dict(zip(source.header, cells))
                if row.get("CODE") == HBA1C and row["UNITS"] == "%" and 5.7 < float(row["VALUE"] or 0) < 20:
                    return row
    raise SystemExit("The demo needs a dataset with an HbA1c result above 5.7%")


def bad_rows(row):
    """(file, what is wrong, line, the rule that keeps the row or None when it should be rejected)"""
    day, who = row["DATE"][:10], row["PATIENT"]

    def lab(**changes):
        changed = {**row, "DATE": f"{day}T23:59:59Z", **changes}
        return ",".join(changed[column] for column in TABLES["observations"]).encode()

    note = {"CODE": "note-1", "DESCRIPTION": "Note", "UNITS": "", "TYPE": "text"}
    labs, diagnoses = "test lab results.csv", "test conditions.csv"
    return [
        (labs, "HbA1c in mg/dL, a unit it never has", lab(VALUE="120", UNITS="mg/dL"), None),
        (labs, "HbA1c of 48 labelled %, really mmol/mol", lab(VALUE="48"), None),
        (labs, "HbA1c in mmol/mol, correctly labelled", lab(VALUE="48", UNITS="mmol/mol"), "unit_converted"),
        (labs, "A number with its type left blank", lab(VALUE="6.6", TYPE=""), "type_corrected"),
        (labs, "A test on 30 February", lab(DATE="2015-02-30"), None),
        (labs, "03/04/2015, in either order", lab(DATE="03/04/2015"), None),
        (labs, "A test before the patient was born", lab(DATE="1800-01-01"), None),
        (labs, "A patient nobody has heard of", lab(PATIENT="nobody"), None),
        (labs, "A blank result", lab(VALUE=""), None),
        (labs, "The same result sent twice", lab(DATE=row["DATE"]), None),
        (labs, "A patient ID typed into a note", lab(VALUE=f"see {who}", **note), "identifying_value"),
        (labs, "A cell too many", lab() + b",extra", None),
        (diagnoses, "A quote that is never closed", f'{day},,{who},test-1,"Cough'.encode(), "stray_quote"),
        (diagnoses, "A letter in an old encoding", f"{day},,{who},test-2,M\xe9ni\xe8re".encode("latin-1"),
         "odd_character"),
    ]


def show(what, response):
    print(f"  {what:<46}{response}")


def main(data=None):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:  # Windows keeps files open
        temp = Path(temp)
        if not data:
            data = temp / "sample"
            write_sample(data)
        (temp / "unzipped").mkdir()
        rows = bad_rows(high_hba1c(data, temp / "unzipped"))
        extra = temp / "extra"
        extra.mkdir()
        numbers = []
        for file, table in [("test lab results.csv", "observations"), ("test conditions.csv", "conditions")]:
            lines = [line for name, _, line, _ in rows if name == file]
            (extra / file).write_bytes(b"\n".join([",".join(TABLES[table]).encode(), *lines]) + b"\n")
            numbers += range(1, len(lines) + 1)
        summary = build([data, extra], temp / "store.duckdb", temp / "key")

        counter = PrivateCounter(temp / "store.duckdb")
        print("Adults with type 2 diabetes and an HbA1c above 5.7% after starting metformin")
        print(f"  {counter.count(Query.model_validate_json(QUESTION.read_text()))}, "
              f"with {len(rows)} bad rows added to {sum(file[1] for file in summary['files']) - len(rows):,}")
        print(f"  Cleaned another way, this answer: {summary['answer_check']}")
        print(f"  Warning: {summary['lost_from_answer']} rejected rows could have changed this answer")

        print("\nBad rows")
        with duckdb.connect(str(temp / "store.duckdb"), read_only=True) as con:
            log = {(file, number): f"{rule}: {reason}" for file, number, rule, reason in
                   con.execute("SELECT * FROM rejected_rows WHERE source_file LIKE 'test %'").fetchall()}
            changed = dict(con.execute(
                "SELECT rule, sum(row_count) FROM rule_counts WHERE action = 'changed' GROUP BY rule").fetchall())
        for (file, what, _, rule), number in zip(rows, numbers):
            if (file, number) in log:
                show(what, f"rejected, {log[file, number]}")
            else:
                show(what, f"kept, {rule} ({changed.get(rule, 0)} row)")

        print("\nQueries")
        for what, criteria in QUERIES:
            try:
                show(what, counter.count(Query.model_validate({"criteria": criteria})))
            except (Refused, UnknownTerm) as refusal:
                show(what, f"{'Refused' if isinstance(refusal, Refused) else 'Unknown'}: {refusal}")
            except ValidationError as error:
                show(what, f"Invalid: {messages.invalid(error.errors())['problems'][0]['problem']}")
        counter.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m clinical.demo")
    parser.add_argument("data", nargs="?", help="the dataset: a folder, a zip or a CSV file")
    main(parser.parse_args().data)
