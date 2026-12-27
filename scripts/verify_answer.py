"""Answer the research question straight from the CSV files, without the pipeline.

It shares no code with clinical/, uses no database and keeps the original dates.
If it agrees with the pipeline, cleaning and date shifting didn't change the answer.
"""

import csv
import sys
from pathlib import Path


def rows(folder, name):
    with open(Path(folder) / name, newline="", encoding="utf-8") as f:
        yield from csv.DictReader(f)


def main(folder):
    birth = {r["Id"]: r["BIRTHDATE"] for r in rows(folder, "patients.csv")}
    diabetic = {r["PATIENT"] for r in rows(folder, "conditions.csv") if r["CODE"] == "44054006"}

    first = {}
    for r in rows(folder, "medications.csv"):
        if "metformin" in r["DESCRIPTION"].lower():
            day = r["START"][:10]
            first[r["PATIENT"]] = min(day, first.get(r["PATIENT"], day))

    # ISO dates sort as text, so adding 18 to the year gives the 18th birthday.
    adults = {p for p, day in first.items() if day >= f"{int(birth[p][:4]) + 18}{birth[p][4:]}"}
    found = {
        r["PATIENT"] for r in rows(folder, "observations.csv")
        if r["CODE"] == "4548-4" and r["PATIENT"] in adults & diabetic
        and float(r["VALUE"]) > 5.7 and r["DATE"][:10] > first[r["PATIENT"]]
    }
    print(len(found) if len(found) >= 10 else "Under 10, so not shown")


main(sys.argv[1])
