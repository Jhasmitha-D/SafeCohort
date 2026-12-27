"""Run the whole pipeline: folder of CSV files in, one de-identified DuckDB store out."""

from pathlib import Path

import duckdb

from .clean import clean_all
from .load import load_raw
from .privacy import check_no_leaks, load_key
from .risk import score_risk

SCHEMA = Path(__file__).parent.parent / "schema.sql"


def build(data_folder, store_path, key_path):
    """Build the store. It only appears at store_path once every step, leak check included, passes."""
    store_path = Path(store_path)
    store_path.parent.mkdir(parents=True, exist_ok=True)
    draft = store_path.with_name(store_path.name + ".draft")
    draft.unlink(missing_ok=True)
    key = load_key(key_path)

    # Raw rows live in memory only. They are never written into the store.
    con = duckdb.connect()
    try:
        con.execute(f"ATTACH '{str(draft).replace(chr(39), chr(39) * 2)}' AS out")
        con.execute("USE out")
        con.execute(SCHEMA.read_text())
        con.execute("SET search_path = 'out,memory,temp'")
        load_raw(con, data_folder)
        clean_all(con, key)
        score_risk(con)
        check_no_leaks(con)
        summary = summarise(con)
        con.execute("USE memory")
        con.execute("DETACH out")
        draft.replace(store_path)
        return summary
    finally:
        con.close()
        draft.unlink(missing_ok=True)


def summarise(con):
    tables = ["patients", "conditions", "medications", "observations"]
    return {
        "kept": {t: con.execute(f"SELECT count(*) FROM out.{t}").fetchone()[0] for t in tables},
        "rules": con.execute(
            "SELECT * FROM out.rule_counts ORDER BY source_file, action, rule"
        ).fetchall(),
        "risk": con.execute("SELECT * FROM out.privacy_risk").fetchall(),
    }
