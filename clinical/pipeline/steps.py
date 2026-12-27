"""Runs the steps of the pipeline one by one, says how each went, and names the one that failed."""

from contextlib import contextmanager
from time import perf_counter

import duckdb


class StepError(Exception):
    """A database error, without the database's own words, because they can quote patient data."""


@contextmanager
def named_step(name, hint=""):
    """Put the step's name on any error inside the `with` block."""
    try:
        yield
    except duckdb.Error as error:
        failure = StepError(f"the database reported {type(error).__name__}{hint}")
        failure.step = name
        raise failure from None
    except Exception as error:
        error.step = getattr(error, "step", name)
        raise


class Steps:
    def __init__(self, connection, say=None):
        self._connection = connection
        self._say = say or (lambda line: None)
        self._number = 0

    def __call__(self, name, work, *values, rows_in=()):
        """Call work(connection, *values), then count the rows of the tables in `rows_in`."""
        self._number += 1
        start = perf_counter()
        with named_step(name):
            result = work(self._connection, *values)
        seconds = perf_counter() - start
        rows = 0
        for table in rows_in:
            rows += self._connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        counted = f"{rows:>10,} rows" if rows_in else ""
        self._say(f"  {self._number:>2}. {name:<44}{counted:<15}{seconds:>7.1f} s")
        return result


def failed_step(error):
    return getattr(error, "step", "getting ready")
