"""Load every source as plain text into four raw tables, so no value is guessed or lost."""

import tempfile
from pathlib import Path

from .lines import REPAIRS, check
from .privacy import IDENTIFYING
from .sources import LABEL_COLUMNS, TABLES, WORDS, InputError, find_sources

KEPT = {
    "patients": [*TABLES["patients"], *(column for column in IDENTIFYING if column != "Id")],
    "conditions": [*TABLES["conditions"], "ENCOUNTER"],
    "medications": [*TABLES["medications"], "ENCOUNTER", "PAYER"],
    "observations": [*TABLES["observations"], "ENCOUNTER"],
}


def load_raw(connection, inputs):
    """Fill raw_<table>, log unreadable rows, and say how each file was read."""
    _make_tables(connection)
    read, supplied = [], set()
    with tempfile.TemporaryDirectory() as temporary_folder:
        sources, skipped = find_sources(inputs, temporary_folder)
        for source in sources:
            _read(connection, source, Path(temporary_folder) / "checked.csv")
            rows = _copy(connection, source) if source.table else _sort_rows(connection, source)
            supplied.update(rows)
            read.append((source.label, rows))
            connection.execute("DROP TABLE part")

    missing = [table for table in TABLES if table not in supplied]
    if missing:
        hint = "".join(f"\n  {label} was not used: {reason}" for label, reason in skipped)
        raise InputError(f"no {' or '.join(missing)} were found{hint}")
    return {"read": read, "skipped": skipped}


def _make_tables(connection):
    for table, columns in KEPT.items():
        listed = ", ".join(f'"{column}" VARCHAR' for column in columns)
        connection.execute(
            f"CREATE TEMP TABLE raw_{table} (source VARCHAR, row_in_file BIGINT, {listed})"
        )
    connection.execute(
        """
        CREATE TEMP TABLE rule_log (
            source_file VARCHAR, rule VARCHAR, action VARCHAR, row_count BIGINT
        )
        """
    )


def _read(connection, source, copy):
    """Load one file into the temp table `part`, and record what was repaired or rejected."""
    checked = check(source.path, copy, source.delimiter, len(source.header))
    wanted = LABEL_COLUMNS | {"DISPENSES"}
    for columns in KEPT.values():
        wanted |= set(columns)
    listed = ", ".join(f'"{column}"' for column in source.header if column in wanted)
    types = {"row_in_file": "BIGINT", **{column: "VARCHAR" for column in source.header}}
    connection.execute(
        f"""
        CREATE TEMP TABLE part AS
        SELECT row_in_file, {listed}
        FROM read_csv(
            ?,
            auto_detect = false,
            header = false,
            delim = ?,
            quote = '"',
            escape = '"',
            new_line = '\\n',
            nullstr = '',
            columns = ?
        )
        """,
        [str(copy), source.delimiter, types],
    )
    copy.unlink()
    loaded = connection.execute("SELECT count(*) FROM part").fetchone()[0]
    if loaded != checked.good:
        raise InputError(f"{source.label} has {checked.good} usable rows but {loaded} were loaded")
    _log_checks(connection, source, checked)


def _log_checks(connection, source, checked):
    _reject(
        connection,
        source,
        "unreadable_row",
        "the line does not have the expected columns",
        "SELECT unnest(?::BIGINT[])",
        [checked.bad],
    )
    for rule in REPAIRS:
        connection.execute(
            "INSERT INTO rule_log VALUES (?, ?, 'changed', ?)",
            [_name(source), rule, checked.repaired[rule]],
        )
    connection.execute(
        "INSERT INTO input_files (source_file, rows_read, repaired) VALUES (?, ?, ?)",
        [source.label, checked.good + len(checked.bad), checked.repaired.total()],
    )


def _name(source):
    return f"{source.table}.csv" if source.table else source.label


def _reject(connection, source, rule, reason, rows, values=()):
    count = connection.execute(
        f"""
        INSERT INTO rejected_rows
        SELECT ?, row_in_file, ?, ?
        FROM ({rows}) AS broken(row_in_file)
        """,
        [source.label, rule, reason, *values],
    ).fetchone()[0]
    connection.execute(
        "INSERT INTO rule_log VALUES (?, ?, 'removed', ?)", [_name(source), rule, count]
    )


def _copy(connection, source, table=None, where="TRUE"):
    table = table or source.table
    columns = ", ".join(f'"{column}"' for column in KEPT[table] if column in source.header)
    rows = connection.execute(
        f"""
        INSERT INTO raw_{table} BY NAME
        SELECT ? AS source, row_in_file, {columns}
        FROM part
        WHERE {where}
        """,
        [source.label],
    ).fetchone()[0]
    return {table: rows}


def _sort_rows(connection, source):
    connection.execute("ALTER TABLE part ADD COLUMN kind VARCHAR")
    connection.execute(f"UPDATE part SET kind = CASE {_kind_tests(source.header)} END")
    _reject(
        connection,
        source,
        "unknown_record",
        "the row can't be matched to a kind of record",
        "SELECT row_in_file FROM part WHERE kind IS NULL",
    )
    kinds = connection.execute(
        "SELECT DISTINCT kind FROM part WHERE kind IS NOT NULL ORDER BY kind"
    ).fetchall()

    counts = {}
    for (table,) in kinds:
        absent = [name for name in TABLES[table] if name not in source.header and name != "Id"]
        if absent:
            raise InputError(f"{source.label} holds {table} but has no column {', '.join(absent)}")
        if table != "patients":
            counts |= _copy(connection, source, table, f"kind = '{table}'")
    if "BIRTHDATE" in source.header:
        counts |= _patients_in(connection, source)
    return counts


def _kind_tests(header):
    """SQL that names a row's table, by its label or by which of its cells are filled."""
    label = next((column for column in header if column in LABEL_COLUMNS), None)
    if label:
        return " ".join(
            f"WHEN lower(trim(\"{label}\")) LIKE '{word}%' THEN '{table}'"
            for word, table in WORDS.items()
        )

    tests = [("DISPENSES", "medications"), ("START", "conditions"), ("CODE", "conditions")]
    if "VALUE" in header:
        tests = [("VALUE", "observations"), ("DATE", "observations"), *tests]
    tests.append(("BIRTHDATE", "patients"))
    return " ".join(
        f"WHEN coalesce(trim(\"{column}\"), '') <> '' THEN '{table}'"
        for column, table in tests
        if column in header
    )


def _patients_in(connection, source):
    """One row per patient, even when every record repeats the patient's details."""
    id_columns = [f'"{column}"' for column in ("Id", "PATIENT") if column in source.header]
    if not id_columns:
        raise InputError(f"{source.label} has no patient ID column")
    details = [column for column in KEPT["patients"] if column != "Id" and column in source.header]
    listed = ", ".join(f'"{column}"' for column in details)
    rows = connection.execute(
        f"""
        INSERT INTO raw_patients BY NAME
        SELECT
            ? AS source,
            min(row_in_file) AS row_in_file,
            CASE
                WHEN kind = 'patients' THEN coalesce({", ".join(id_columns)})
                ELSE {id_columns[-1]}
            END AS "Id",
            {listed}
        FROM part
        WHERE kind = 'patients'
           OR (kind IS NOT NULL AND coalesce(trim(BIRTHDATE), '') <> '')
        GROUP BY ALL
        """,
        [source.label],
    ).fetchone()[0]
    return {"patients": rows} if rows else {}
