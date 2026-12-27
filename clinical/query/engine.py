"""Turns a query into SQL, then decides whether its count is safe to release."""
from pathlib import Path
from threading import Lock

import duckdb

from .model import Criterion, Query

MIN_COUNT = 10
REFUSAL = "Refused: this count cannot be released under the privacy rules."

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


def too_close(a: set, b: set) -> bool:
    """Could comparing these two groups point at fewer than MIN_COUNT patients?"""
    only_a, only_b = len(a - b), len(b - a)
    # Identical groups also tell: nobody in one group fails the other's criteria.
    # One empty side alone is normal: the narrower query sits inside the wider one.
    return (only_a == only_b == 0
            or 0 < only_a < MIN_COUNT or 0 < only_b < MIN_COUNT)


class PrivateCounter:
    """The only way to get a count. Patient sets never leave this class."""

    def __init__(self, store: str | Path, history: str | Path | None = None):
        self._db = duckdb.connect(str(store), read_only=True)
        # Holds answered queries only, never patients or counts.
        self._history = Path(history or f"{store}.answered.jsonl")
        self._lock = Lock()
        self._answered = {}  # meaning of the query -> patients it counted
        if self._history.exists():
            for line in self._history.read_text().splitlines():
                old = Query.model_validate_json(line)
                self._answered[old.meaning()] = self._patients(old)

    def close(self):
        self._db.close()

    def _patients(self, query: Query) -> set:
        return {row[0] for row in self._db.execute(*query_sql(query)).fetchall()}

    def count(self, query: Query) -> int:
        with self._lock:
            group, key = self._patients(query), query.meaning()
            others = (g for k, g in self._answered.items() if k != key)
            if len(group) < MIN_COUNT or any(too_close(group, g) for g in others):
                raise Refused
            if key not in self._answered:
                with self._history.open("a") as f:  # save before answering
                    f.write(query.model_dump_json(exclude_defaults=True) + "\n")
                self._answered[key] = group
            return len(group)
