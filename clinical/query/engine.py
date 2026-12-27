"""Turns a query into SQL, then decides whether its count is safe to release."""
import json
from pathlib import Path
from threading import Lock

import duckdb

from .model import Criterion, Query

MIN_COUNT = 10
REFUSAL = "Refused: this count cannot be released under the privacy rules."
UNKNOWN = "No diagnosis, drug or lab here has that code. Pick one from the list of searchable names."
QUESTION = Path(__file__).parent / "research_question.json"

# type: (table, code test, date column, age column)
TABLES = {
    "diagnosis": ("conditions", "code = ?", "start_date", "age_at_start"),
    "drug": (
        # A combination such as 'glipizide / metformin' counts for each ingredient.
        "medications", "list_contains(string_split(generic_name, ' / '), ?)",
        "start_date", "age_at_start"),
    "lab": ("observations", "code = ?", "obs_date", "age_at_obs"),
}


class Refused(Exception):
    """Always carries the same words, so it never says which rule applied."""

    def __init__(self):
        super().__init__(REFUSAL)


class UnknownTerm(Exception):
    """The same words whether a code doesn't exist or too few patients have it."""

    def __init__(self):
        super().__init__(UNKNOWN)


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


def split(cells: list[set], group: set) -> list[set]:
    """Divide every cell into the patients inside and outside the group."""
    return [part for cell in cells for part in (cell & group, cell - group) if part]


class PrivateCounter:
    """The only way to get a count. Patient sets never leave this class.

    Answered queries divide all patients into cells: people in one cell got the same yes or no from
    every query. Combining answers can't describe a group smaller than a cell, however many are
    combined, so a query is refused if it would leave a cell with fewer than MIN_COUNT patients.
    """

    def __init__(self, store: str | Path, history: str | Path | None = None):
        self._db = duckdb.connect(str(store), read_only=True)
        # Holds answered queries only, never patients or counts.
        self._history = Path(history or f"{store}.answered.jsonl")
        self._lock = Lock()
        self.terms = find_terms(self._db)
        self._known = {(term["type"], term["code"]) for term in self.terms}
        self._answered = {}  # meaning of the query -> patients it counted
        self._cells = [{row[0] for row in self._db.execute("SELECT patient_id FROM patients").fetchall()}]
        self._dataset = (self._db.execute("SELECT dataset_id FROM dataset").fetchone() or [None])[0]
        # The research question counts as answered from the start, so no other query can block it.
        question = Query.model_validate_json(QUESTION.read_text())
        if self._is_safe(question.meaning(), self._patients(question)):
            self._remember(question.meaning(), self._patients(question))
        if self._history.exists():
            for line in self._history.read_text().splitlines():
                entry = json.loads(line)
                if entry.get("dataset") == self._dataset:  # answers about other data don't matter
                    old = Query.model_validate(entry["query"])
                    self._remember(old.meaning(), self._patients(old))

    def close(self):
        self._db.close()

    def _patients(self, query: Query) -> set:
        return {row[0] for row in self._db.execute(*query_sql(query)).fetchall()}

    def _is_safe(self, meaning, group: set) -> bool:
        if len(group) < MIN_COUNT:
            return False
        # Two queries with the same patients tell that nobody fits one but not the other.
        if any(group == other for known, other in self._answered.items() if known != meaning):
            return False
        return all(len(cell) >= MIN_COUNT for cell in split(self._cells, group))

    def _remember(self, meaning, group: set):
        self._answered[meaning] = group
        self._cells = split(self._cells, group)

    def count(self, query: Query) -> int:
        for c in query.criteria:
            if (c.type, c.code) not in self._known:
                raise UnknownTerm
        with self._lock:
            meaning = query.meaning()
            if meaning not in self._answered:
                group = self._patients(query)
                if not self._is_safe(meaning, group):
                    raise Refused
                entry = {"dataset": self._dataset, "query": query.model_dump(exclude_defaults=True)}
                with self._history.open("a") as f:  # save before answering
                    f.write(json.dumps(entry) + "\n")
                self._remember(meaning, group)
            return len(self._answered[meaning])
