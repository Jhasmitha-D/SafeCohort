"""Answer the research question straight from the CSV files, without the pipeline."""

import csv
import sys
from pathlib import Path


def rows(folder, name):
    with open(Path(folder) / name, newline="", encoding="utf-8") as file:
        yield from csv.DictReader(file)


def main(folder):
    birth = {row["Id"]: row["BIRTHDATE"] for row in rows(folder, "patients.csv")}
    diabetic = {
        row["PATIENT"] for row in rows(folder, "conditions.csv") if row["CODE"] == "44054006"
    }

    first = {}
    for row in rows(folder, "medications.csv"):
        if "metformin" in row["DESCRIPTION"].lower():
            day = row["START"][:10]
            first[row["PATIENT"]] = min(day, first.get(row["PATIENT"], day))

    adults = {
        patient
        for patient, day in first.items()
        if day >= f"{int(birth[patient][:4]) + 18}{birth[patient][4:]}"
    }
    found = {
        row["PATIENT"]
        for row in rows(folder, "observations.csv")
        if row["CODE"] == "4548-4"
        and row["PATIENT"] in adults & diabetic
        and float(row["VALUE"]) > 5.7
        and row["DATE"][:10] > first[row["PATIENT"]]
    }
    print(len(found) if len(found) >= 10 else "Under 10, so not shown")


main(sys.argv[1])
