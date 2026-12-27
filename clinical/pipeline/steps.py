"""Runs the steps of the pipeline one by one, says how each went, and names the one that failed."""
from time import perf_counter

import duckdb


class StepError(Exception):
    """A database error, without the database's own words, because they can quote patient data."""


class Steps:
    def __init__(self, con, say=None):
        self._con, self._say, self._number = con, say or (lambda line: None), 0

    def __call__(self, name, work, *values, rows_in=()):
        """Call work(con, *values). `rows_in` lists the tables whose rows are counted afterwards."""
        self._number += 1
        start = perf_counter()
        try:
            result = work(self._con, *values)
        except duckdb.Error as error:
            failure = StepError(f"the database reported {type(error).__name__}")
            failure.step = name
            raise failure from None
        except Exception as error:
            error.step = name
            raise
        seconds = perf_counter() - start
        rows = sum(self._con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in rows_in)
        counted = f"{rows:>10,} rows" if rows_in else ""
        self._say(f"  {self._number:>2}. {name:<44}{counted:<15}{seconds:>7.1f} s")
        return result


def failed_step(error):
    """For messages: the step an error came from."""
    return getattr(error, "step", "getting ready")
