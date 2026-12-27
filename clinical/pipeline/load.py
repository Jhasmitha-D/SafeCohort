"""Load every source as plain text into four raw tables, so no value is guessed or lost.

Each row keeps the file (`source`) and the row number in it (`rn`).
"""

import tempfile
from pathlib import Path

from .lines import REPAIRS, check
from .privacy import IDENTIFYING
from .sources import LABEL_COLUMNS, TABLES, WORDS, InputError, find_sources

# What each raw table keeps. Identifying columns are loaded only to check that none gets out.
# Columns read when a file has them, on top of the required ones.
KEPT = {
    "patients": [*TABLES["patients"], *(c for c in IDENTIFYING if c != "Id")],
    "conditions": [*TABLES["conditions"], "ENCOUNTER"],
    "medications": [*TABLES["medications"], "ENCOUNTER", "PAYER"],
    "observations": [*TABLES["observations"], "ENCOUNTER"],
}


def load_raw(con, inputs):
    """Fill raw_<table>, log unreadable rows, and say how each file was read."""
    for table, columns in KEPT.items():
        listed = ", ".join(f'"{column}" VARCHAR' for column in columns)
        con.execute(f"CREATE TEMP TABLE raw_{table} (source VARCHAR, rn BIGINT, {listed})")

    # Every rule adds a line per file, even when it finds nothing. They are totalled at the end.
    con.execute("CREATE TEMP TABLE rule_log (source_file VARCHAR, rule VARCHAR, action VARCHAR, row_count BIGINT)")

    read, supplied = [], set()
    with tempfile.TemporaryDirectory() as temp:
        sources, skipped = find_sources(inputs, temp)
        for source in sources:
            _read(con, source, Path(temp) / "checked.csv")
            rows = _copy(con, source) if source.table else _sort_rows(con, source)
            supplied.update(rows)
            read.append((source.label, rows))
            con.execute("DROP TABLE part")
    missing = [table for table in TABLES if table not in supplied]
    if missing:
        hint = "".join(f"\n  {label} was not used: {reason}" for label, reason in skipped)
        raise InputError(f"no {' or '.join(missing)} were found{hint}")
    return {"read": read, "skipped": skipped}


def _read(con, source, copy):
    """Load one file into the temp table `part`, and record what was repaired or rejected."""
    checked = check(source.path, copy, source.delimiter, len(source.header))
    wanted = {c for columns in KEPT.values() for c in columns} | LABEL_COLUMNS | {"DISPENSES"}
    listed = ", ".join(f'"{column}"' for column in source.header if column in wanted)
    names = {"rn": "BIGINT", **{column: "VARCHAR" for column in source.header}}
    con.execute(
        f"""CREATE TEMP TABLE part AS SELECT rn, {listed}
            FROM read_csv(?, auto_detect = false, header = false, delim = ?, quote = '"',
                          escape = '"', new_line = '\\n', nullstr = '', columns = ?)""",
        [str(copy), source.delimiter, names],
    )
    copy.unlink()  # it holds raw data
    loaded = con.execute("SELECT count(*) FROM part").fetchone()[0]
    if loaded != checked.good:
        raise InputError(f"{source.label} has {checked.good} usable rows but {loaded} were loaded")

    _reject(con, source, "unreadable_row", "the line does not have the expected columns",
            "SELECT unnest(?::BIGINT[])", [checked.bad])
    for rule in REPAIRS:
        con.execute("INSERT INTO rule_log VALUES (?, ?, 'changed', ?)",
                    [_name(source), rule, checked.repaired[rule]])
    con.execute("INSERT INTO input_files (source_file, rows_read, repaired) VALUES (?, ?, ?)",
                [source.label, checked.good + len(checked.bad), checked.repaired.total()])


def _name(source):
    return f"{source.table}.csv" if source.table else source.label


def _reject(con, source, rule, reason, rows, values=()):
    count = con.execute(
        f"INSERT INTO rejected_rows SELECT ?, rn, ?, ? FROM ({rows}) t(rn)",
        [source.label, rule, reason, *values],
    ).fetchone()[0]
    con.execute("INSERT INTO rule_log VALUES (?, ?, 'removed', ?)", [_name(source), rule, count])


def _copy(con, source, table=None, where="true"):
    table = table or source.table
    columns = ", ".join(f'"{c}"' for c in KEPT[table] if c in source.header)
    rows = con.execute(
        f"INSERT INTO raw_{table} BY NAME SELECT ? AS source, rn, {columns} FROM part WHERE {where}",
        [source.label],
    ).fetchone()[0]
    return {table: rows}


def _sort_rows(con, source):
    """Send each row of a combined file to its table, by its label or by which cells are filled."""
    def filled(column):
        return f"coalesce(trim(\"{column}\"), '') <> ''" if column in source.header else "false"

    label = next((c for c in source.header if c in LABEL_COLUMNS), None)
    if label:
        words = " ".join(f"WHEN lower(trim(\"{label}\")) LIKE '{word}%' THEN '{table}'"
                         for word, table in WORDS.items())
        kind = f"CASE {words} END"
    else:
        lab = f"{filled('VALUE')} OR {filled('DATE')}" if "VALUE" in source.header else "false"
        kind = f"""CASE WHEN {lab} THEN 'observations'
                        WHEN {filled('DISPENSES')} THEN 'medications'
                        WHEN {filled('START')} OR {filled('CODE')} THEN 'conditions'
                        WHEN {filled('BIRTHDATE')} THEN 'patients' END"""
    con.execute(f"ALTER TABLE part ADD COLUMN kind VARCHAR; UPDATE part SET kind = {kind}")
    _reject(con, source, "unknown_record", "the row can't be matched to a kind of record",
            "SELECT rn FROM part WHERE kind IS NULL")

    counts = {}
    for (table,) in con.execute("SELECT DISTINCT kind FROM part WHERE kind IS NOT NULL ORDER BY 1").fetchall():
        absent = [c for c in TABLES[table] if c not in source.header and c != "Id"]
        if absent:
            raise InputError(f"{source.label} holds {table} but has no column {', '.join(absent)}")
        if table != "patients":
            counts |= _copy(con, source, table, f"kind = '{table}'")
    if "BIRTHDATE" in source.header:
        counts |= _patients_in(con, source)
    return counts


def _patients_in(con, source):
    """One row per patient, even when every record repeats the patient's details."""
    ids = [f'"{c}"' for c in ("Id", "PATIENT") if c in source.header]
    if not ids:
        raise InputError(f"{source.label} has no patient ID column")
    others = [c for c in KEPT["patients"] if c != "Id" and c in source.header]
    listed = ", ".join(f'"{c}"' for c in others)
    # A record's own Id comes second: in a combined file only patient rows use Id for the patient.
    who = f"CASE WHEN kind = 'patients' THEN coalesce({', '.join(ids)}) ELSE {ids[-1]} END"
    rows = con.execute(
        f"""INSERT INTO raw_patients BY NAME
            SELECT ? AS source, min(rn) AS rn, {who} AS "Id", {listed} FROM part
            WHERE kind = 'patients' OR (kind IS NOT NULL AND coalesce(trim(BIRTHDATE), '') <> '')
            GROUP BY ALL""",
        [source.label],
    ).fetchone()[0]
    return {"patients": rows} if rows else {}
