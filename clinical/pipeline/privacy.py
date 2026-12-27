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

NAMES = ["FIRST", "LAST", "MAIDEN"]
ADDRESS = ["ADDRESS", "CITY", "COUNTY", "ZIP", "LAT", "LON"]
# Columns of patients.csv that identify someone, directly or through where they live.
IDENTIFYING = ["Id", "SSN", "DRIVERS", "PASSPORT", *NAMES, "BIRTHPLACE", *ADDRESS]

# made-up ID: (first letters, the columns it replaces). The column names match the store.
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
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\b\d{3}-\d{2}-\d{4}\b", re.I)
MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
CONTACT_PATTERN = re.compile(
    r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\b\d{1,2}([-/.])\d{1,2}\1(\d{4}|\d{2})\b"   # dates
    rf"|\b\d{{1,2}}[ -]{MONTH}[ -]\d{{4}}|\b{MONTH} \d{{1,2}},? \d{{4}}"            # dates in words
    r"|(?<!\d)\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\d)|\b\d{3}-\d{4}\b"             # phone numbers
    r"|\+\d[\d ().-]{7,}\d|\b\d{5}[ -]\d{5}\b"                                   # with a country code
    r"|\S@\S", re.I)
WORD = re.compile(r"[^\W_]+")
LONGEST = 8  # words in one identifying value

# Some surnames and cities are also everyday result words. On their own these identify nobody.
RESULT_WORDS = set("""normal abnormal positive negative clear cloudy high low none white black brown yellow
    red green gray grey strong weak small large long short good fair poor stable mild moderate severe""".split())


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


def make_ids(con, key):
    """Everything needed to make up IDs and shift dates, plus an ID for the dataset itself."""
    _add_macros(con, key)
    # Row order and file layout don't change it.
    totals = [str(con.execute(
        f"SELECT coalesce(sum(hash(t)), 0) FROM (SELECT * EXCLUDE (source, rn) FROM raw_{table}) t"
    ).fetchone()[0]) for table in TABLES]
    con.execute("INSERT INTO dataset SELECT made_up_dataset_id(?)", ["-".join(totals)])


def _add_macros(con, key):
    """Define made_up_<column>() and shift_days() in SQL, each with its own secret.

    The hash is keyed, so nobody can rebuild the mapping by hashing known names or IDs.
    """
    con.execute(
        """CREATE TEMP MACRO tidy(text) AS nullif(lower(trim(text)), '');
           CREATE TEMP MACRO keyed(secret, text) AS sha256(secret || sha256(secret || text))""")
    for column, letter in [(c, letter) for c, (letter, _) in MADE_UP.items()] + [("dataset_id", "D")]:
        con.execute(f"""CREATE TEMP MACRO made_up_{column}(text) AS
                        '{letter}' || left(keyed('{_secret(key, column)}', tidy(text)), 16)""")
    # From 1 to MAX_SHIFT_DAYS days back, the same for all of one patient's dates.
    con.execute(f"""CREATE TEMP MACRO shift_days(patient) AS
                    (('0x' || left(keyed('{_secret(key, "shift")}', patient), 15))::BIGINT
                     % {MAX_SHIFT_DAYS} + 1)::INTEGER""")


def _secret(key, purpose):
    return hmac.new(key, purpose.encode(), hashlib.sha256).hexdigest()


def replacements(columns):
    """SQL that turns the identifying columns of a table into its made-up ID columns."""
    listed = []
    for made_up, (_, originals) in MADE_UP.items():
        if set(originals) <= set(columns):
            joined = originals[0] if len(originals) == 1 else (
                "concat_ws('|', " + ", ".join(f"tidy({c})" for c in originals) + ")")
            listed.append(f"made_up_{made_up}({joined}) AS {made_up}")
    return ", ".join(listed)


class Identifying:
    """Knows every identifying value in the input, and finds them inside other text."""

    def __init__(self, con):
        self.values, names, places = set(), set(), set()
        for column in IDENTIFYING:
            written = [value for (value,) in
                       con.execute(f'SELECT DISTINCT "{column}" FROM raw_patients').fetchall() if value]
            found = {_plain(value) for value in written}
            self.values |= found
            if column == "SSN":  # also when written without the dashes
                self.values |= {value.replace(" ", "") for value in found}
            names |= found | _name_parts(written) if column in NAMES else set()
            places |= found if column in ("CITY", "COUNTY") else set()
        for table in ("conditions", "medications", "observations"):
            for column in ("ENCOUNTER", "PAYER") if table == "medications" else ("ENCOUNTER",):
                # IDs in the usual long format are found by their shape.
                self.values |= {_plain(value) for (value,) in con.execute(
                    f"SELECT DISTINCT {column} FROM raw_{table} WHERE length({column}) <> 36").fetchall()}
        self.values.discard("")
        # A word used in diagnosis, drug or test names says nothing about a person.
        everyday = set(RESULT_WORDS)
        for table in ("conditions", "medications", "observations"):
            for (text,) in con.execute(
                    f"""SELECT DESCRIPTION FROM raw_{table} WHERE DESCRIPTION IS NOT NULL
                        GROUP BY 1 HAVING count(DISTINCT PATIENT) >= 10""").fetchall():
                everyday.update(_plain(text).split())
        self.words = {w for w in names | places if " " not in w and len(w) > 1} - everyday

    def in_text(self, text):
        return bool(CONTACT_PATTERN.search(text)) or self.in_name(text)

    def in_name(self, text):
        """For file names, where a date is normal."""
        words = _plain(text).split()
        return self.in_code(text) or any(
            " ".join(words[start:end]) in self.values
            for start in range(len(words))
            for end in range(start + 1, min(start + LONGEST, len(words)) + 1)
            if end - start > 1 or words[start][0].isdigit() and len(words[start]) > 4)

    def in_code(self, text):
        """For codes, where a plain number is normal."""
        plain = _plain(text)
        return bool(ID_PATTERN.search(text)) or any(
            word in self.words or word in self.values and re.search(r"[a-z]", word)
            and re.search(r"\d", word) for word in [*plain.split(), *_joined(text).split(), plain])


def _name_parts(names):
    """Other ways to write a name: O'Brien-Smith gives obrien, smith and obriensmith."""
    parts = set()
    for name in names:
        words = _joined(name).split()
        parts |= {"".join(words), *(word for word in words if len(word) >= 4)}
    return parts


def _joined(text):
    """Plain words, with O'Brien as one word and without the 's of O'Brien's."""
    return _plain(re.sub(r"['’](s\b)?", "", text, flags=re.I))


def _plain(text):
    """Lower-case words with one space between them, without accents or punctuation."""
    letters = unicodedata.normalize("NFKD", text.lower())
    return " ".join(WORD.findall("".join(c for c in letters if not unicodedata.combining(c))))


def remove_identifying(con, known):
    """Blank identifying text in the raw tables, so one careless note costs a note and not the run."""
    for table, column, check in [
        *((table, "CODE", known.in_code) for table in ("conditions", "medications", "observations")),
        *((table, "DESCRIPTION", known.in_text) for table in ("conditions", "medications", "observations")),
        ("observations", "VALUE", known.in_text), ("observations", "UNITS", known.in_text),
    ]:
        # Results are numbers, but one of 9 or more digits is a phone or ID number. Very long text is
        # dropped later, whatever it holds.
        texts = con.execute(
            f"""SELECT DISTINCT {column} FROM raw_{table} WHERE length({column}) <= 1000
                AND ('{column}' = 'CODE' OR try_cast({column} AS DOUBLE) IS NULL
                     OR regexp_full_match(trim({column}), '\\+?\\d{{9,}}'))""").fetchall()
        found = [text for (text,) in texts if check(text)]
        rows = con.execute(
            f"""UPDATE raw_{table} SET {column} = {"NULL" if column == "DESCRIPTION" else f"'{REMOVED}'"}
                WHERE {column} IN (SELECT unnest(?::VARCHAR[]))""", [found]).fetchone()[0] if found else 0
        if column != "CODE":  # a row without a code is rejected, and counted there
            con.execute("INSERT INTO rule_log VALUES (?, ?, 'changed', ?)",
                        [f"{table}.csv", f"identifying_{column.lower()}", rows])


def check_no_leaks(con, known):
    """The last gate: search every text in the finished store once more. Any match stops the run."""
    fixed = {"rule", "action", "reason", "dataset", "known_details", "label"}  # words from this program
    columns = con.execute(
        """SELECT table_name, column_name FROM duckdb_columns()
           WHERE database_name = 'out' AND data_type = 'VARCHAR'"""
    ).fetchall()
    for table, column in columns:
        if column in fixed:
            continue
        if column.endswith("_id"):
            leaks = con.execute(f"""SELECT count(*) FROM out.{table}
                                    WHERE NOT regexp_full_match({column}, '[A-Z][0-9a-f]{{16}}')""").fetchone()[0]
        else:
            check = {"code": known.in_code, "source_file": known.in_name}.get(column, known.in_text)
            leaks = any(check(text) for (text,) in con.execute(
                f"SELECT DISTINCT {column} FROM out.{table} WHERE {column} IS NOT NULL").fetchall())
        if leaks:
            # Name the place, never the value.
            raise LeakError(f"identifying text found in {table}.{column}")
