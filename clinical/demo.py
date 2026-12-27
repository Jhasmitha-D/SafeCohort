"""python -m clinical.demo DATA   Add bad rows to the dataset, then show how each is handled."""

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

HBA1C = "4548-4"
DIABETES = {"type": "diagnosis", "code": "44054006"}
FIRST = {**DIABETES, "first": True}
QUERIES = [
    ("Attack in 3 steps: everyone with diabetes", [DIABETES]),
    ("  of those, first recorded by age 40", [{**FIRST, "max_age": 40}]),
    ("  and from age 42, which leaves only age 41", [{**FIRST, "min_age": 42}]),
    ("Attack: narrow it to diabetes by age 5", [{**DIABETES, "max_age": 5}]),
    ("A code that is rare or doesn't exist", [{"type": "diagnosis", "code": "000"}]),
    ("Attack: ask for the patient IDs too", [{**DIABETES, "show": "patient_id"}]),
]


def high_hba1c(data, temporary_folder):
    for source in find_sources([data], temporary_folder)[0]:
        if "VALUE" in source.header:
            lines = (line.decode() for line, _ in read_lines(source.path))
            next(lines)
            for cells in csv.reader(lines, delimiter=source.delimiter):
                row = dict(zip(source.header, cells))
                if (
                    row.get("CODE") == HBA1C
                    and row["UNITS"] == "%"
                    and 5.7 < float(row["VALUE"] or 0) < 20
                ):
                    return row
    raise SystemExit("The demo needs a dataset with an HbA1c result above 5.7%")


def bad_rows(row):
    """(file, what is wrong, line, the rule that keeps the row or None when it is rejected)"""
    day, patient = row["DATE"][:10], row["PATIENT"]
    labs, diagnoses = "test lab results.csv", "test conditions.csv"

    def lab(**changes):
        changed = {**row, "DATE": f"{day}T23:59:59Z", **changes}
        return ",".join(changed[column] for column in TABLES["observations"]).encode()

    wrong_unit = lab(VALUE="120", UNITS="mg/dL")
    other_unit = lab(VALUE="48", UNITS="mmol/mol")
    note = lab(VALUE=f"see {patient}", CODE="note-1", DESCRIPTION="Note", UNITS="", TYPE="text")
    open_quote = f'{day},,{patient},test-1,"Cough'.encode()
    old_encoding = f"{day},,{patient},test-2,M\xe9ni\xe8re".encode("latin-1")
    return [
        (labs, "HbA1c in mg/dL, a unit it never has", wrong_unit, None),
        (labs, "HbA1c of 48 labelled %, really mmol/mol", lab(VALUE="48"), None),
        (labs, "HbA1c in mmol/mol, correctly labelled", other_unit, "unit_converted"),
        (labs, "A number with its type left blank", lab(VALUE="6.6", TYPE=""), "type_corrected"),
        (labs, "A test on 30 February", lab(DATE="2015-02-30"), None),
        (labs, "03/04/2015, in either order", lab(DATE="03/04/2015"), None),
        (labs, "A test before the patient was born", lab(DATE="1800-01-01"), None),
        (labs, "A patient nobody has heard of", lab(PATIENT="nobody"), None),
        (labs, "A blank result", lab(VALUE=""), None),
        (labs, "The same result sent twice", lab(DATE=row["DATE"]), None),
        (labs, "A patient ID typed into a note", note, "identifying_value"),
        (labs, "A cell too many", lab() + b",extra", None),
        (diagnoses, "A quote that is never closed", open_quote, "stray_quote"),
        (diagnoses, "A letter in an old encoding", old_encoding, "odd_character"),
    ]


def show(what, response):
    print(f"  {what:<46}{response}")


def main(data):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary_folder:
        folder = Path(temporary_folder)
        store, extra, unzipped = folder / "store.duckdb", folder / "extra", folder / "unzipped"
        extra.mkdir()
        unzipped.mkdir()

        rows = bad_rows(high_hba1c(data, unzipped))
        numbers = write_rows(rows, extra)
        summary = build([data, extra], store, folder / "key")

        counter = PrivateCounter(store)
        show_answer(counter, summary, len(rows))
        show_bad_rows(store, rows, numbers)
        show_queries(counter)
        counter.close()


def write_rows(rows, folder):
    numbers = []
    for name, table in [
        ("test lab results.csv", "observations"),
        ("test conditions.csv", "conditions"),
    ]:
        lines = [line for file, _, line, _ in rows if file == name]
        header = ",".join(TABLES[table]).encode()
        (folder / name).write_bytes(b"\n".join([header, *lines]) + b"\n")
        numbers += range(1, len(lines) + 1)
    return numbers


def show_answer(counter, summary, added):
    answer = counter.count(Query.model_validate_json(QUESTION.read_text()))
    rows_read = sum(read for _, read, *_ in summary["files"]) - added
    print("Adults with type 2 diabetes and an HbA1c above 5.7% after starting metformin")
    print(f"  {answer}, with {added} bad rows added to {rows_read:,}")
    print(f"  Cleaned another way, this answer: {summary['answer_check']}")
    print(f"  Warning: {summary['lost_from_answer']} rejected rows could have changed this answer")


def show_bad_rows(store, rows, numbers):
    with duckdb.connect(str(store), read_only=True) as connection:
        rejected = connection.execute(
            "SELECT * FROM rejected_rows WHERE source_file LIKE 'test %'"
        ).fetchall()
        changed = connection.execute(
            "SELECT rule, sum(row_count) FROM rule_counts WHERE action = 'changed' GROUP BY rule"
        ).fetchall()
    reasons = {(file, number): f"{rule}: {reason}" for file, number, rule, reason in rejected}
    changed = dict(changed)

    print("\nBad rows")
    for (file, what, _, rule), number in zip(rows, numbers):
        if (file, number) in reasons:
            show(what, f"rejected, {reasons[file, number]}")
        else:
            show(what, f"kept, {rule} ({changed.get(rule, 0)} row)")


def show_queries(counter):
    print("\nQueries")
    for what, criteria in QUERIES:
        try:
            show(what, counter.count(Query.model_validate({"criteria": criteria})))
        except Refused as refusal:
            show(what, f"Refused: {refusal}")
        except UnknownTerm as unknown:
            show(what, f"Unknown: {unknown}")
        except ValidationError as error:
            problems = messages.invalid(error.errors())["problems"]
            show(what, f"Invalid: {problems[0]['problem']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m clinical.demo")
    parser.add_argument("data", help="the dataset: a folder, a zip or a CSV file")
    main(parser.parse_args().data)
