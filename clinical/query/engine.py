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

# type: (table, code test, date column, age column)
TABLES = {
    "diagnosis": ("conditions", "code = ?", "start_date", "age_at_start"),
    "drug": (
        # A combination such as 'glipizide / metformin' counts for each ingredient.
        "medications", "list_contains(string_split(generic_name, ' / '), ?)",
        "start_date", "age_at_start"),
    "lab": ("observations", "code = ?", "obs_date", "age_at_obs"),
}


class NoCount(Exception):
    """Carries the full reply from messages.py."""

    def __init__(self, reply: dict):
        super().__init__(reply["message"])
        self.reply = reply


class Refused(NoCount):
    """Never says which rule applied."""


class UnknownTerm(NoCount):
    """The same whether a code doesn't exist or too few patients have it."""


def find_terms(db) -> list[dict]:
    """Names people can search for. A name is only listed when MIN_COUNT patients or more have it."""
    return [dict(zip(("type", "code", "name", "unit"), row)) for row in db.execute(
        f"""WITH uses AS (
                SELECT 'diagnosis' AS type, code, description AS name, NULL AS unit, patient_id FROM conditions
                UNION ALL SELECT 'lab', code, description, unit, patient_id FROM observations
                UNION ALL SELECT 'drug', i, i, NULL, patient_id
                    FROM medications, unnest(string_split(generic_name, ' / ')) t(i)
            ), listed AS (
                SELECT type, code FROM uses GROUP BY ALL HAVING count(DISTINCT patient_id) >= {MIN_COUNT}
            ), names AS (
                SELECT type, code, name, max(unit) AS unit, count(DISTINCT patient_id) AS n FROM uses
                WHERE name IS NOT NULL GROUP BY type, code, name HAVING n >= {MIN_COUNT}
            )
            SELECT type, code, coalesce(arg_max(name, (n, name)), code), any_value(unit)
            FROM listed LEFT JOIN names USING (type, code) GROUP BY type, code ORDER BY ALL""").fetchall()]


class UnusableStore(Exception):
    """The store can't be read, so it has to be built again."""

    def __init__(self, store, why):
        super().__init__(f"{store} {why}. Build it again with: python -m clinical PATH_TO_DATA --out {store}")


def open_store(store: str | Path):
    """Open the store for reading, after checking that it has every column this version uses."""
    columns = "SELECT table_name, column_name FROM duckdb_columns() WHERE NOT internal"
    with duckdb.connect() as fresh:
        fresh.execute(SCHEMA.read_text())
        needed = set(fresh.execute(columns).fetchall())
    try:
        db = duckdb.connect(str(store), read_only=True)
    except duckdb.Error:
        raise UnusableStore(store, "is damaged, or another program is using it") from None
    if not needed <= set(db.execute(columns).fetchall()):
        db.close()
        raise UnusableStore(store, "was made by an older version")
    return db


def criterion_sql(c: Criterion, after_step: str | None) -> tuple[str, list]:
    """One row per matching patient, with the day of their first matching event."""
    table, has_code, day, age = TABLES[c.type]
    where, params = ["TRUE"], [c.code]
    if c.first:  # chosen before the age and value filters, so they test that event
        where.append(f"e.{day} = e.earliest")
    if after_step:
        where.append(f"e.{day} > a.first_day")
    for column, op, limit in [
        (age, ">=", c.min_age), (age, "<=", c.max_age),
        ("value_num", ">", c.above), ("value_num", ">=", c.at_least),
        ("value_num", "<", c.below), ("value_num", "<=", c.at_most),
    ]:
        if limit is not None:
            where.append(f"e.{column} {op} ?")
            params.append(limit)
    join = f"JOIN {after_step} a USING (patient_id)" if after_step else ""
    return f"""
        SELECT patient_id, min(e.{day}) AS first_day
        FROM (SELECT *, min({day}) OVER (PARTITION BY patient_id) AS earliest
              FROM {table} WHERE {has_code}) e {join}
        WHERE {" AND ".join(where)}
        GROUP BY patient_id""", params


def query_sql(query: Query) -> tuple[str, list]:
    """One step per criterion, then keep the patients found in every step."""
    steps, params, step_of = [], [], {}
    for i, c in enumerate(query.criteria):
        sql, values = criterion_sql(c, step_of.get(c.after))
        steps.append(f"s{i} AS ({sql})")
        params += values
        if c.name:
            step_of[c.name] = f"s{i}"
    joins = "".join(f" JOIN s{i} USING (patient_id)" for i in range(1, len(steps)))
    return f"WITH {', '.join(steps)} SELECT patient_id FROM s0{joins}", params


def independent(cells: list[int], size: int) -> bool:
    """Do these cells, read as rows of `size` zeros and ones, tell every query apart?

    Gaussian elimination. Working modulo a prime can only lead to an extra refusal, never a leak.
    """
    pivots = {}  # column -> reduced row that starts there
    for cell in cells:
        row = [cell >> i & 1 for i in range(size)]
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
    """The only way to get a count. Patient sets never leave this class.

    Answered queries divide all patients into cells: people in one cell got the same yes or no from
    every query. Adding and subtracting counts gives away a small group when everyone in a large cell
    cancels out and only small cells, or nobody, are left. That can't happen as long as the large
    cells alone tell all the queries apart, so a query that would break this is refused.
    """

    def __init__(self, store: str | Path, history: str | Path | None = None):
        self._db = open_store(store)
        # Holds answered queries only, never patients or counts.
        self._history = Path(history or f"{store}.answered.jsonl")
        self._lock = Lock()
        self.terms = find_terms(self._db)
        self._known = {(term["type"], term["code"]) for term in self.terms}
        self._answered = {}  # meaning of the query -> patients it counted
        # One bit per answered query, set for the patients it counted. Bit 0 is everyone, because the
        # total number of patients is public.
        self._bits = {row[0]: 1 for row in self._db.execute("SELECT patient_id FROM patients").fetchall()}
        self._dataset = (self._db.execute("SELECT dataset_id FROM dataset").fetchone() or [None])[0]
        # The research question counts as answered from the start, so no other query can block it.
        question = Query.model_validate_json(QUESTION.read_text())
        self._question = question.meaning()
        if self._is_safe(self._patients(question)):
            self._remember(question.meaning(), self._patients(question))
        if self._history.exists():
            for line in self._history.read_text().splitlines():
                entry = json.loads(line)
                if entry.get("dataset") == self._dataset:  # answers about other data don't matter
                    old = Query.model_validate(entry["query"])
                    self._remember(old.meaning(), self._patients(old))

    def close(self):
        self._db.close()

    def cleaning_check(self, query: Query) -> dict | None:
        """Whether the answer depends on how the data was cleaned. Only the research question has this."""
        label = self._db.execute("SELECT label FROM answer_check").fetchone()
        return messages.cleaning_check(label[0]) if label and query.meaning() == self._question else None

    def _patients(self, query: Query) -> set:
        return {row[0] for row in self._db.execute(*query_sql(query)).fetchall()}

    def _is_safe(self, group: set) -> bool:
        if len(group) < MIN_COUNT:
            return False
        size = len(self._answered) + 2  # everyone, the answered queries and this one
        cells = Counter(bits | (patient in group) << (size - 1) for patient, bits in self._bits.items())
        return independent([cell for cell, patients in cells.items() if patients >= MIN_COUNT], size)

    def _remember(self, meaning, group: set):
        self._answered[meaning] = group
        for patient in group:
            self._bits[patient] |= 1 << len(self._answered)

    def count(self, query: Query) -> int:
        for c in query.criteria:
            if (c.type, c.code) not in self._known:
                raise UnknownTerm(messages.unknown_term(c, self.terms, MIN_COUNT))
        with self._lock:
            meaning = query.meaning()
            if meaning not in self._answered:
                group = self._patients(query)
                if not self._is_safe(group):
                    raise Refused(messages.refusal(query, self.terms, MIN_COUNT))
                entry = {"dataset": self._dataset, "query": query.model_dump(exclude_defaults=True)}
                with self._history.open("a") as f:  # save before answering
                    f.write(json.dumps(entry) + "\n")
                self._remember(meaning, group)
            return len(self._answered[meaning])
