"""python scripts/make_profile.py STORE   Summarise the real dataset for the generated sample.

The live demo and the tests can't hold patient data, so they use patients drawn from this summary.
It holds whole percentages and typical lab values of large groups, never a record.
"""

import json
import sys
from pathlib import Path

import duckdb

PROFILE = Path(__file__).parent.parent / "clinical" / "sample_profile.json"
MIN_GROUP = 300  # patients behind every number
LEVELS = [0.05, 0.25, 0.5, 0.75, 0.95]
DIABETES = "patient_id IN (SELECT patient_id FROM conditions WHERE code = '44054006')"


def main(store):
    con = duckdb.connect(store, read_only=True)
    everyone = con.execute("SELECT count(*) FROM patients").fetchone()[0]

    def common(table, name):
        rows = con.execute(
            f"""SELECT code, description, count(DISTINCT patient_id) AS n FROM {table}
                WHERE code <> '44054006' AND {name} <> 'metformin'
                GROUP BY ALL HAVING n >= {MIN_GROUP} ORDER BY n DESC LIMIT 25""").fetchall()
        return [[code, text, round(100 * n / everyone)] for code, text, n in rows]

    def values(code, who="true"):
        found, n = con.execute(
            f"""SELECT quantile_cont(value_num, {LEVELS}), count(DISTINCT patient_id)
                FROM observations WHERE code = ? AND {who}""", [code]).fetchone()
        assert n >= MIN_GROUP
        return [round(value, 1) for value in found]

    diabetic, treated = con.execute(
        f"""SELECT count(DISTINCT patient_id),
                   count(DISTINCT patient_id) FILTER (WHERE patient_id IN (
                       SELECT patient_id FROM medications WHERE generic_name = 'metformin'))
            FROM patients WHERE {DIABETES}""").fetchone()
    labs = con.execute(
        f"""SELECT code, arg_max(description, code), any_value(unit), count(DISTINCT patient_id) AS n
            FROM observations WHERE value_num IS NOT NULL AND code <> '4548-4'
            GROUP BY code ORDER BY n DESC, code LIMIT 25""").fetchall()
    PROFILE.write_text(json.dumps({
        "women": round(100 * con.execute("SELECT avg((gender = 'F')::INT) FROM patients").fetchone()[0]),
        "diabetes": round(100 * diabetic / everyone),
        "metformin_if_diabetes": round(100 * treated / diabetic),
        "hba1c_if_diabetes": values("4548-4", DIABETES),
        "hba1c_otherwise": values("4548-4", f"NOT {DIABETES}"),
        "diagnoses": common("conditions", "description"),
        "drugs": common("medications", "generic_name"),
        "labs": [[code, text, unit, values(code)] for code, text, unit, _ in labs],
    }, indent=1) + "\n", encoding="utf-8")


main(sys.argv[1])
