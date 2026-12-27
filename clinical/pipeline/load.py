"""Read the four CSV files as plain text, so no value is guessed or lost on the way in."""

import csv
from pathlib import Path

COLUMNS = {
    "patients": ["Id", "BIRTHDATE", "DEATHDATE", "GENDER"],
    "conditions": ["START", "STOP", "PATIENT", "CODE", "DESCRIPTION"],
    "medications": ["START", "STOP", "PATIENT", "CODE", "DESCRIPTION"],
    "observations": ["DATE", "PATIENT", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"],
}


class InputError(Exception):
    """The data folder can't be used at all."""


def load_raw(con, folder):
    """Create raw_<file> tables with a row number `rn`, and log unreadable lines."""
    folder = Path(folder)
    missing = [f"{name}.csv" for name in COLUMNS if not (folder / f"{name}.csv").is_file()]
    if missing:
        raise InputError(f"{folder} is missing {', '.join(missing)}")

    for name, needed in COLUMNS.items():
        path = folder / f"{name}.csv"
        with open(path, newline="", encoding="utf-8-sig") as f:
            header = next(csv.reader(f), [])
        absent = [column for column in needed if column not in header]
        if absent:
            raise InputError(f"{name}.csv has no column {', '.join(absent)}")
        # The columns are named outright, so one odd line can't change how the file is read.
        con.execute(
            f"""CREATE TEMP TABLE raw_{name} AS
                SELECT row_number() OVER () AS rn, *
                FROM read_csv(?, auto_detect = false, header = true, delim = ',', quote = '"',
                              escape = '"', columns = ?, nullstr = '', parallel = false,
                              store_rejects = true, rejects_table = 'bad_{name}',
                              rejects_scan = 'scan_{name}')""",
            [str(path), {column: "VARCHAR" for column in header}],
        )
        _log_unreadable(con, name)


def _log_unreadable(con, name):
    # The header is line 1, so data row 1 is line 2.
    bad = con.execute(f"SELECT DISTINCT line - 1 FROM bad_{name} ORDER BY 1").fetchall()
    for (row,) in bad:
        # Skipped lines got no number. Shift later rows so rn still points at the source file.
        con.execute(f"UPDATE raw_{name} SET rn = rn + 1 WHERE rn >= ?", [row])
        con.execute(
            "INSERT INTO rejected_rows VALUES (?, ?, 'unreadable_row', "
            "'the line does not have the expected columns')",
            [f"{name}.csv", row],
        )
