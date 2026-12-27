"""Turns a query into SQL, then decides whether its count is safe to release."""

import json
from collections import Counter
from pathlib import Path
from threading import Lock

import duckdb

from . import messages
from .model import Criterion, Query

MIN_COUNT = 10
PRIME = 2**61 - 1
QUESTION = Path(__file__).parent / "research_question.json"
SCHEMA = Path(__file__).parent.parent / "schema.sql"

TABLES = {
    "diagnosis": ("conditions", "code = ?", "start_date", "age_at_start"),
    "drug": (
        "medications",
        "list_contains(string_split(generic_name, ' / '), ?)",
        "start_date",
        "age_at_start",
    ),
    "lab": ("observations", "code = ?", "obs_date", "age_at_obs"),
}


class NoCount(Exception):
    def __init__(self, reply: dict):
        super().__init__(reply["message"])
        self.reply = reply


class Refused(NoCount):
    """Never says which rule applied."""


class UnknownTerm(NoCount):
    """The same whether a code doesn't exist or too few patients have it."""


def find_terms(database) -> list[dict]:
    """Names people can search for. Each is listed only when MIN_COUNT patients or more have it."""
    rows = database.execute(
        f"""
        WITH uses AS (
            SELECT 'diagnosis' AS type, code, description AS name, NULL AS unit, patient_id
            FROM conditions
            UNION ALL
            SELECT 'lab', code, description, unit, patient_id
            FROM observations
            UNION ALL
            SELECT 'drug', ingredient, ingredient, NULL, patient_id
            FROM medications,
                 unnest(string_split(generic_name, ' / ')) AS ingredients(ingredient)
        ),
        listed AS (
            SELECT type, code
            FROM uses
            GROUP BY type, code
            HAVING count(DISTINCT patient_id) >= {MIN_COUNT}
        ),
        names AS (
            SELECT type, code, name, max(unit) AS unit, count(DISTINCT patient_id) AS patients
            FROM uses
            WHERE name IS NOT NULL
            GROUP BY type, code, name
            HAVING patients >= {MIN_COUNT}
        )
        SELECT type, code, coalesce(arg_max(name, (patients, name)), code), any_value(unit)
        FROM listed LEFT JOIN names USING (type, code)
        GROUP BY type, code
        ORDER BY ALL
        """
    ).fetchall()
    return [dict(zip(("type", "code", "name", "unit"), row)) for row in rows]


class UnusableStore(Exception):
    def __init__(self, store, why):
        super().__init__(
            f"{store} {why}. Build it again with: python -m clinical PATH_TO_DATA --out {store}"
        )


def open_store(store: str | Path):
    """Open the store for reading, after checking that it has every column this version uses."""
    columns = "SELECT table_name, column_name FROM duckdb_columns() WHERE NOT internal"
    with duckdb.connect() as fresh:
        fresh.execute(SCHEMA.read_text())
        needed = set(fresh.execute(columns).fetchall())
    try:
        database = duckdb.connect(str(store), read_only=True)
    except duckdb.Error:
        raise UnusableStore(store, "is damaged, or another program is using it") from None
    if not needed <= set(database.execute(columns).fetchall()):
        database.close()
        raise UnusableStore(store, "was made by an older version")
    return database


def criterion_sql(criterion: Criterion, earlier_step: str | None) -> tuple[str, list]:
    """One row per matching patient, with the day of their first matching event."""
    table, has_code, day, age = TABLES[criterion.type]
    tests, values = ["TRUE"], [criterion.code]
    if criterion.first:
        tests.append(f"events.{day} = events.earliest")
    if earlier_step:
        tests.append(f"events.{day} > {earlier_step}.first_day")
    for column, comparison, limit in [
        (age, ">=", criterion.min_age),
        (age, "<=", criterion.max_age),
        ("value_num", ">", criterion.above),
        ("value_num", ">=", criterion.at_least),
        ("value_num", "<", criterion.below),
        ("value_num", "<=", criterion.at_most),
    ]:
        if limit is not None:
            tests.append(f"events.{column} {comparison} ?")
            values.append(limit)
    join = f"JOIN {earlier_step} USING (patient_id)" if earlier_step else ""
    sql = f"""
        SELECT patient_id, min(events.{day}) AS first_day
        FROM (
            SELECT *, min({day}) OVER (PARTITION BY patient_id) AS earliest
            FROM {table}
            WHERE {has_code}
        ) AS events
        {join}
        WHERE {" AND ".join(tests)}
        GROUP BY patient_id
    """
    return sql, values


def query_sql(query: Query) -> tuple[str, list]:
    """One step per criterion, then keep the patients found in every step."""
    steps, values, step_of = [], [], {}
    for number, criterion in enumerate(query.criteria, 1):
        sql, step_values = criterion_sql(criterion, step_of.get(criterion.after))
        steps.append(f"step_{number} AS ({sql})")
        values += step_values
        if criterion.name:
            step_of[criterion.name] = f"step_{number}"
    joins = " ".join(
        f"JOIN step_{number} USING (patient_id)" for number in range(2, len(steps) + 1)
    )
    return f"WITH {', '.join(steps)} SELECT patient_id FROM step_1 {joins}", values


def independent(cells: list[int], size: int) -> bool:
    """Do these cells, read as rows of `size` zeros and ones, tell every query apart?"""
    pivots = {}
    for cell in cells:
        row = [cell >> position & 1 for position in range(size)]
        for column in range(size):
            if not row[column]:
                continue
            if column not in pivots:
                inverse = pow(row[column], -1, PRIME)
                pivots[column] = [value * inverse % PRIME for value in row]
                break
            factor, known = row[column], pivots[column]
            row = [(value - factor * other) % PRIME for value, other in zip(row, known)]
        if len(pivots) == size:
            return True
    return False


class PrivateCounter:
    """The only way to get a count. PRIVACY.md explains the guard against combined queries."""

    def __init__(self, store: str | Path, history: str | Path | None = None):
        self._database = open_store(store)
        self._history = Path(history or f"{store}.answered.jsonl")
        self._lock = Lock()
        self.terms = find_terms(self._database)
        self._known = {(term["type"], term["code"]) for term in self.terms}
        self._dataset = self._first_value("SELECT dataset_id FROM dataset")

        patients = self._database.execute("SELECT patient_id FROM patients").fetchall()
        self._answered = {}
        self._cell_of = {patient: 1 for (patient,) in patients}
        self._reserve_question()
        self._read_history()

    def close(self):
        self._database.close()

    def count(self, query: Query) -> int:
        for criterion in query.criteria:
            if (criterion.type, criterion.code) not in self._known:
                raise UnknownTerm(messages.unknown_term(criterion, self.terms, MIN_COUNT))
        with self._lock:
            meaning = query.meaning()
            if meaning not in self._answered:
                group = self._patients(query)
                if not self._is_safe(group):
                    raise Refused(messages.refusal(query, self.terms, MIN_COUNT))
                self._save(query)
                self._remember(meaning, group)
            return len(self._answered[meaning])

    def cleaning_check(self, query: Query) -> dict | None:
        """Whether the answer depends on the cleaning. Only the research question has this."""
        label = self._first_value("SELECT label FROM answer_check")
        if label and query.meaning() == self._question:
            return messages.cleaning_check(label)
        return None

    def _first_value(self, sql):
        row = self._database.execute(sql).fetchone()
        return row[0] if row else None

    def _patients(self, query: Query) -> set:
        rows = self._database.execute(*query_sql(query)).fetchall()
        return {patient for (patient,) in rows}

    def _reserve_question(self):
        """Count the research question as answered, so no other query can block it."""
        question = Query.model_validate_json(QUESTION.read_text())
        self._question = question.meaning()
        group = self._patients(question)
        if self._is_safe(group):
            self._remember(self._question, group)

    def _read_history(self):
        if not self._history.exists():
            return
        for line in self._history.read_text().splitlines():
            entry = json.loads(line)
            if entry.get("dataset") == self._dataset:
                query = Query.model_validate(entry["query"])
                self._remember(query.meaning(), self._patients(query))

    def _save(self, query: Query):
        entry = {"dataset": self._dataset, "query": query.model_dump(exclude_defaults=True)}
        with self._history.open("a") as file:
            file.write(json.dumps(entry) + "\n")

    def _remember(self, meaning, group: set):
        self._answered[meaning] = group
        for patient in group:
            self._cell_of[patient] |= 1 << len(self._answered)

    def _is_safe(self, group: set) -> bool:
        """Do the large cells alone still tell all the queries apart, this one included?"""
        if len(group) < MIN_COUNT:
            return False
        position = len(self._answered) + 1
        cells = Counter(
            cell | (patient in group) << position for patient, cell in self._cell_of.items()
        )
        large_cells = [cell for cell, patients in cells.items() if patients >= MIN_COUNT]
        return independent(large_cells, position + 1)
