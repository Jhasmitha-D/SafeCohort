"""Made-up patient IDs, per-patient date shifts, and the check that nothing identifying got out."""

import hashlib
import hmac
import re
import secrets
from pathlib import Path

MAX_SHIFT_DAYS = 365

# Columns of patients.csv that identify someone, directly or through where they live.
IDENTIFYING = [
    "Id", "SSN", "DRIVERS", "PASSPORT", "FIRST", "LAST", "MAIDEN",
    "BIRTHPLACE", "ADDRESS", "CITY", "COUNTY", "ZIP", "LAT", "LON",
]
ID_PATTERN = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\b\d{3}-\d{2}-\d{4}\b", re.I
)


class LeakError(Exception):
    """An output holds something identifying, so it must not be released."""


def load_key(path):
    """Read the secret key, or make one. The same key gives the same made-up IDs every run."""
    path = Path(path)
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    key = path.read_text().strip()
    if len(key) < 32:
        raise ValueError(f"{path} doesn't hold a usable key")
    return key.encode()


def _digest(key, purpose, patient):
    return hmac.new(key, f"{purpose}:{patient}".encode(), hashlib.sha256).hexdigest()


def made_up_id(key, patient):
    # Keyed, so nobody can rebuild the mapping by hashing known patient IDs.
    return "P" + _digest(key, "id", patient)[:16]


def shift_days(key, patient):
    """Days to move all of one patient's dates back, from 1 to MAX_SHIFT_DAYS."""
    return int(_digest(key, "shift", patient), 16) % MAX_SHIFT_DAYS + 1


def check_no_leaks(con):
    """Compare every distinct text in the output with every identifying value in the input."""
    present = {row[0] for row in con.execute("DESCRIBE raw_patients").fetchall()}
    secret = set()
    for column in IDENTIFYING:
        if column in present:
            rows = con.execute(f'SELECT DISTINCT lower(trim("{column}")) FROM raw_patients').fetchall()
            secret.update(value for (value,) in rows if value)

    columns = con.execute(
        """SELECT table_name, column_name FROM duckdb_columns()
           WHERE database_name = 'out' AND data_type = 'VARCHAR'"""
    ).fetchall()
    for table, column in columns:
        for (text,) in con.execute(f"SELECT DISTINCT {column} FROM out.{table}").fetchall():
            if text is None:
                continue
            words = text.lower().split()
            if ID_PATTERN.search(text) or text.lower() in secret or _phrase_in(words, secret):
                # Name the place, never the value.
                raise LeakError(f"identifying text found in {table}.{column}")
    return len(columns)


def _phrase_in(words, secret):
    """True when a multi-word value, or one mixing letters and digits, appears inside the text."""
    for start in range(len(words)):
        for end in range(start + 1, min(start + 6, len(words)) + 1):
            phrase = " ".join(words[start:end]).strip(".,;:()'\"")
            distinctive = end - start > 1 or re.search(r"[a-z]\d|\d[a-z]|\d-\d", phrase)
            if distinctive and phrase in secret:
                return True
    return False
