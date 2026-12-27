"""The store file: written as a draft, and put in place only when every step has passed."""
from contextlib import contextmanager
from pathlib import Path

import duckdb

SCHEMA = Path(__file__).parent.parent / "schema.sql"


@contextmanager
def new_store(path):
    """Gives a database connection with the new, empty store attached as `out`.

    If anything inside the `with` block fails, the draft is deleted and the old store stays as it was.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(path.name + ".draft")
    draft.unlink(missing_ok=True)
    _check_free(path)

    # Raw rows live in memory only. They are never written into the store.
    con = duckdb.connect()
    try:
        con.execute(f"ATTACH '{str(draft).replace(chr(39), chr(39) * 2)}' AS out")
        con.execute("USE out")
        con.execute(SCHEMA.read_text())
        con.execute("SET search_path = 'out,memory,temp'")
        yield con
        con.execute("USE memory")
        con.execute("DETACH out")
        _check_free(path)  # a server may have started since
        draft.replace(path)
    finally:
        con.close()
        draft.unlink(missing_ok=True)


def _check_free(store_path):
    """Windows won't replace a file another program has open. Say so before the long build, not after."""
    if not store_path.exists():
        return
    moved = store_path.with_name(store_path.name + ".moved")
    try:
        store_path.replace(moved)
        moved.replace(store_path)
    except PermissionError:
        raise PermissionError(f"{store_path} is in use. Stop the running query server (press Ctrl+C in its "
                              "window), then run this again") from None
