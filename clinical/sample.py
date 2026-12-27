"""Generate test patients from the statistics of the supplied dataset.

No original record is used or needed: every patient is drawn from the percentages and typical lab
values in sample_profile.json, which scripts/make_profile.py works out from the real store.
"""

import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

from .pipeline.sources import TABLES

PROFILE = Path(__file__).parent / "sample_profile.json"
SIZE = 3000
LEVELS = [0.05, 0.25, 0.5, 0.75, 0.95]


def write_sample(folder):
    """Write the four CSV files. The seed is fixed, so everyone gets the same patients."""
    rng, profile = random.Random(2026), json.loads(PROFILE.read_text(encoding="utf-8"))
    tables = {name: [] for name in TABLES}

    def chance(percent):
        return rng.random() * 100 < percent

    def draw(values):
        """A value between the listed levels, spread the way the real ones are."""
        at = rng.uniform(LEVELS[0], LEVELS[-1])
        step = max(i for i, level in enumerate(LEVELS[:-1]) if level <= at)
        share = (at - LEVELS[step]) / (LEVELS[step + 1] - LEVELS[step])
        return f"{values[step] + share * (values[step + 1] - values[step]):.1f}"

    def day():
        return date(2010, 1, 1) + timedelta(rng.randrange(3650))

    def add_lab(who, code, name, unit, values):
        tables["observations"].append([f"{day()}T09:00:00Z", who, code, name, draw(values), unit, "numeric"])

    for _ in range(SIZE):
        who = f"{rng.getrandbits(32):08x}-0000-4000-8000-{rng.getrandbits(48):012x}"
        born = date(1930, 1, 1) + timedelta(rng.randrange(25000))
        tables["patients"].append([who, born, "", "F" if chance(profile["women"]) else "M"])
        diabetic = chance(profile["diabetes"])
        if diabetic:
            tables["conditions"].append([day(), "", who, "44054006", "Diabetes"])
            if chance(profile["metformin_if_diabetes"]):
                tables["medications"].append(
                    [f"{day()}T09:00:00Z", "", who, "860975",
                     "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"])
        for code, name, percent in profile["diagnoses"]:
            if chance(percent):
                tables["conditions"].append([day(), "", who, code, name])
        for code, name, percent in profile["drugs"]:
            if chance(percent):
                tables["medications"].append([f"{day()}T09:00:00Z", "", who, code, name])
        hba1c = profile["hba1c_if_diabetes" if diabetic else "hba1c_otherwise"]
        for _ in range(4):
            add_lab(who, "4548-4", "Hemoglobin A1c/Hemoglobin.total in Blood", "%", hba1c)
        for lab in profile["labs"]:
            add_lab(who, *lab)

    folder.mkdir()
    for name, rows in tables.items():
        with open(folder / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([TABLES[name], *rows])
