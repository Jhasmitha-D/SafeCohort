"""The store file: written as a draft, and put in place only when every step has passed."""

from contextlib import contextmanager
from pathlib import Path

import duckdb

from .steps import named_step

SCHEMA = Path(__file__).parent.parent / "schema.sql"


@contextmanager
def new_store(path):
    """Give a connection with the new store attached as `out`, and save it only if all goes well."""
    path = Path(path)
    draft = path.with_name(path.name + ".draft")
    hint = f". Check that {path.parent} can be written to and that the disk has free space"
    connection = duckdb.connect()
    try:
        with named_step("opening the store", hint):
            path.parent.mkdir(parents=True, exist_ok=True)
            draft.unlink(missing_ok=True)
            _check_free(path)
            _attach(connection, draft)

        yield connection

        with named_step("saving the store", hint):
            connection.execute("USE memory")
            connection.execute("DETACH out")
            _check_free(path)
            draft.replace(path)
    finally:
        connection.close()
        draft.unlink(missing_ok=True)


def _attach(connection, draft):
    quoted = str(draft).replace("'", "''")
    connection.execute(f"ATTACH '{quoted}' AS out")
    connection.execute("USE out")
    connection.execute(SCHEMA.read_text())
    connection.execute("SET search_path = 'out,memory,temp'")


def _check_free(store_path):
    """Windows won't replace a file another program has open. Say so before the long build."""
    if not store_path.exists():
        return
    moved = store_path.with_name(store_path.name + ".moved")
    try:
        store_path.replace(moved)
        moved.replace(store_path)
    except PermissionError:
        raise PermissionError(
            f"{store_path} is in use. Stop the running query server (press Ctrl+C in its "
            "window), then run this again"
        ) from None
