"""A small made-up dataset: 62 patients, 40 with diabetes, 15 who fit the research question."""

import csv

import pytest

from clinical.pipeline.sources import TABLES


@pytest.fixture(scope="session")
def dataset(tmp_path_factory):
    folder = tmp_path_factory.mktemp("made-up") / "data"
    folder.mkdir()
    rows = {table: [] for table in TABLES}
    for number in range(62):
        patient = f"{number:08x}-0000-4000-8000-{number:012x}"
        has_diabetes, takes_metformin = number < 40, number < 25
        hba1c = "6.5" if number < 15 or number >= 50 else "5.2"
        born = "1980-01-01"
        if number == 25:
            born = "1974-01-01"
        elif 25 < number < 40:
            born = "1930-01-01"

        rows["patients"].append([patient, born, "", "F"])
        rows["observations"].append(
            ["2016-01-01T09:00:00Z", patient, "4548-4", "HbA1c", hba1c, "%", "numeric"]
        )
        if has_diabetes:
            rows["conditions"].append(["2015-06-01", "", patient, "44054006", "Diabetes"])
        if takes_metformin:
            name = "Metformin 500 MG Oral Tablet"
            rows["medications"].append(["2015-07-01T09:00:00Z", "", patient, "860975", name])

    for table, columns in TABLES.items():
        with open(folder / f"{table}.csv", "w", newline="", encoding="utf-8") as file:
            csv.writer(file).writerows([columns, *rows[table]])
    return folder


@pytest.fixture(scope="session")
def dataset_store(dataset, tmp_path_factory):
    from clinical.pipeline.run import build

    folder = tmp_path_factory.mktemp("store")
    build(dataset, folder / "store.duckdb", folder / "key")
    return str(folder / "store.duckdb")
