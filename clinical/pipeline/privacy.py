"""Made-up IDs, per-patient date shifts, and the search for identifying text."""

import hashlib
import hmac
import re
import secrets
import unicodedata
from pathlib import Path

from .sources import TABLES

MAX_SHIFT_DAYS = 365
REMOVED = "[removed]"
MAX_SEARCHED = 1000

NAMES = ["FIRST", "LAST", "MAIDEN"]
ADDRESS = ["ADDRESS", "CITY", "COUNTY", "ZIP", "LAT", "LON"]
IDENTIFYING = ["Id", "SSN", "DRIVERS", "PASSPORT", *NAMES, "BIRTHPLACE", *ADDRESS]

MADE_UP = {
    "patient_id": ("P", ["Id"]),
    "name_id": ("N", NAMES),
    "address_id": ("A", ADDRESS),
    "birthplace_id": ("B", ["BIRTHPLACE"]),
    "ssn_id": ("S", ["SSN"]),
    "license_id": ("L", ["DRIVERS"]),
    "passport_id": ("T", ["PASSPORT"]),
    "encounter_id": ("E", ["ENCOUNTER"]),
    "payer_id": ("Y", ["PAYER"]),
}

ID_PATTERN = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\b\d{3}-\d{2}-\d{4}\b",
    re.IGNORECASE,
)
MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
CONTACT_PATTERN = re.compile(
    r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\b\d{1,2}([-/.])\d{1,2}\1(\d{4}|\d{2})\b"
    rf"|\b\d{{1,2}}[ -]{MONTH}[ -]\d{{4}}|\b{MONTH} \d{{1,2}},? \d{{4}}"
    r"|(?<!\d)\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\d)|\b\d{3}-\d{4}\b"
    r"|\+\d[\d ().-]{7,}\d|\b\d{5}[ -]\d{5}\b"
    r"|\S@\S",
    re.IGNORECASE,
)
MADE_UP_PATTERN = re.compile(r"[A-Z][0-9a-f]{16}")
WORD = re.compile(r"[^\W_]+")
LONGEST = 8

RESULT_WORDS = {
    *("normal", "abnormal", "positive", "negative", "clear", "cloudy", "high", "low", "none"),
    *("white", "black", "brown", "yellow", "red", "green", "gray", "grey"),
    *("strong", "weak", "small", "large", "long", "short", "good", "fair", "poor"),
    *("stable", "mild", "moderate", "severe"),
}
EVENT_TABLES = ("conditions", "medications", "observations")
PROGRAM_WORDS = {"rule", "action", "reason", "dataset", "known_details", "label"}


class LeakError(Exception):
    """An output holds something identifying, so it must not be released."""


def load_key(path):
    path = Path(path)
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    key = path.read_text().strip()
    if len(key) < 32:
        raise ValueError(f"{path} doesn't hold a usable key")
    return key.encode()


def make_ids(connection, key):
    """Define the SQL that makes up IDs and shifts dates, and give the dataset itself an ID."""
    _add_macros(connection, key)
    totals = []
    for table in TABLES:
        total = connection.execute(
            f"""
            SELECT coalesce(sum(hash(content)), 0)
            FROM (SELECT * EXCLUDE (source, row_in_file) FROM raw_{table}) AS content
            """
        ).fetchone()[0]
        totals.append(str(total))
    connection.execute("INSERT INTO dataset SELECT made_up_dataset_id(?)", ["-".join(totals)])


def _add_macros(connection, key):
    connection.execute(
        """
        CREATE TEMP MACRO tidy(text) AS nullif(lower(trim(text)), '');
        CREATE TEMP MACRO keyed(secret, text) AS sha256(secret || sha256(secret || text))
        """
    )
    letters = {name: letter for name, (letter, _) in MADE_UP.items()} | {"dataset_id": "D"}
    for name, letter in letters.items():
        connection.execute(
            f"""
            CREATE TEMP MACRO made_up_{name}(text) AS
                '{letter}' || left(keyed('{_secret(key, name)}', tidy(text)), 16)
            """
        )
    connection.execute(
        f"""
        CREATE TEMP MACRO shift_days(patient) AS (
            ('0x' || left(keyed('{_secret(key, "shift")}', patient), 15))::BIGINT
            % {MAX_SHIFT_DAYS} + 1
        )::INTEGER
        """
    )


def _secret(key, purpose):
    return hmac.new(key, purpose.encode(), hashlib.sha256).hexdigest()


def replacements(columns):
    """SQL that turns the identifying columns of a table into its made-up ID columns."""
    listed = []
    for made_up, (_, originals) in MADE_UP.items():
        if not set(originals) <= set(columns):
            continue
        original = originals[0]
        if len(originals) > 1:
            tidied = ", ".join(f"tidy({column})" for column in originals)
            original = f"concat_ws('|', {tidied})"
        listed.append(f"made_up_{made_up}({original}) AS {made_up}")
    return ", ".join(listed)


class Identifying:
    """Knows every identifying value in the input, and finds them inside other text."""

    def __init__(self, connection):
        self.values = set()
        names_and_places = self._learn_patients(connection)
        self._learn_record_ids(connection)
        self.values.discard("")
        everyday = self._everyday_words(connection)
        self.words = {
            word
            for word in names_and_places
            if " " not in word and len(word) > 1 and word not in everyday
        }

    def _learn_patients(self, connection):
        """Remember every value that identifies a patient, and return the names and places."""
        names_and_places = set()
        for column in IDENTIFYING:
            rows = connection.execute(f'SELECT DISTINCT "{column}" FROM raw_patients').fetchall()
            written = [value for (value,) in rows if value]
            found = {_plain(value) for value in written}
            self.values |= found
            if column == "SSN":
                self.values |= {value.replace(" ", "") for value in found}
            if column in NAMES:
                names_and_places |= found | _name_parts(written)
            if column in ("CITY", "COUNTY"):
                names_and_places |= found
        return names_and_places

    def _learn_record_ids(self, connection):
        columns = [(table, "ENCOUNTER") for table in EVENT_TABLES] + [("medications", "PAYER")]
        for table, column in columns:
            rows = connection.execute(
                f"SELECT DISTINCT {column} FROM raw_{table} WHERE length({column}) <> 36"
            ).fetchall()
            self.values |= {_plain(value) for (value,) in rows}

    def _everyday_words(self, connection):
        """Words in the names of common diagnoses, drugs and tests say nothing about a person."""
        everyday = set(RESULT_WORDS)
        for table in EVENT_TABLES:
            rows = connection.execute(
                f"""
                SELECT DESCRIPTION
                FROM raw_{table}
                WHERE DESCRIPTION IS NOT NULL
                GROUP BY DESCRIPTION
                HAVING count(DISTINCT PATIENT) >= 10
                """
            ).fetchall()
            for (text,) in rows:
                everyday.update(_plain(text).split())
        return everyday

    def in_text(self, text):
        return bool(CONTACT_PATTERN.search(text)) or self.in_name(text)

    def in_name(self, text):
        """For file names, where a date is normal."""
        return self.in_code(text) or self._has_known_value(_plain(text).split())

    def _has_known_value(self, words):
        """Is any run of words an identifying value? One word alone must be a long number."""
        for start, first in enumerate(words):
            if first[0].isdigit() and len(first) > 4 and first in self.values:
                return True
            for end in range(start + 2, min(start + LONGEST, len(words)) + 1):
                if " ".join(words[start:end]) in self.values:
                    return True
        return False

    def in_code(self, text):
        """For codes, where a plain number is normal."""
        if ID_PATTERN.search(text):
            return True
        plain = _plain(text)
        for word in [*plain.split(), *_joined(text).split(), plain]:
            mixed = re.search(r"[a-z]", word) and re.search(r"\d", word)
            if word in self.words or (mixed and word in self.values):
                return True
        return False


def _name_parts(names):
    """Other ways to write a name: O'Brien-Smith gives obrien, smith and obriensmith."""
    parts = set()
    for name in names:
        words = _joined(name).split()
        parts |= {"".join(words), *(word for word in words if len(word) >= 4)}
    return parts


def _joined(text):
    """Plain words, with O'Brien as one word and without the 's of O'Brien's."""
    return _plain(re.sub(r"['’](s\b)?", "", text, flags=re.IGNORECASE))


def _plain(text):
    """Lower-case words with one space between them, without accents or punctuation."""
    letters = unicodedata.normalize("NFKD", text.lower())
    without_accents = "".join(letter for letter in letters if not unicodedata.combining(letter))
    return " ".join(WORD.findall(without_accents))


def remove_identifying(connection, known):
    """Blank identifying text in the raw tables, so a careless note costs a note and not the run."""
    for table in EVENT_TABLES:
        _remove_from(connection, table, "CODE", known.in_code)
        _remove_from(connection, table, "DESCRIPTION", known.in_text)
    _remove_from(connection, "observations", "VALUE", known.in_text)
    _remove_from(connection, "observations", "UNITS", known.in_text)


def _remove_from(connection, table, column, is_identifying):
    any_number = "TRUE" if column == "CODE" else f"try_cast({column} AS DOUBLE) IS NULL"
    texts = connection.execute(
        f"""
        SELECT DISTINCT {column}
        FROM raw_{table}
        WHERE length({column}) <= {MAX_SEARCHED}
          AND ({any_number} OR regexp_full_match(trim({column}), '\\+?\\d{{9,}}'))
        """
    ).fetchall()
    found = [text for (text,) in texts if is_identifying(text)]
    rows = 0
    if found:
        replacement = None if column == "DESCRIPTION" else REMOVED
        rows = connection.execute(
            f"""
            UPDATE raw_{table} SET {column} = ?
            WHERE {column} IN (SELECT unnest(?::VARCHAR[]))
            """,
            [replacement, found],
        ).fetchone()[0]
    if column != "CODE":
        connection.execute(
            "INSERT INTO rule_log VALUES (?, ?, 'changed', ?)",
            [f"{table}.csv", f"identifying_{column.lower()}", rows],
        )


def check_no_leaks(connection, known):
    """The last gate: search every text in the finished store. Any match stops the run."""
    columns = connection.execute(
        """
        SELECT table_name, column_name
        FROM duckdb_columns()
        WHERE database_name = 'out' AND data_type = 'VARCHAR'
        """
    ).fetchall()
    for table, column in columns:
        if column not in PROGRAM_WORDS and _leaks(connection, known, table, column):
            raise LeakError(f"identifying text found in {table}.{column}")


def _leaks(connection, known, table, column):
    texts = connection.execute(
        f"SELECT DISTINCT {column} FROM out.{table} WHERE {column} IS NOT NULL"
    ).fetchall()
    if column.endswith("_id"):
        return any(not MADE_UP_PATTERN.fullmatch(text) for (text,) in texts)
    checks = {"code": known.in_code, "source_file": known.in_name}
    is_identifying = checks.get(column, known.in_text)
    return any(is_identifying(text) for (text,) in texts)
