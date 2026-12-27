"""Find the CSV files in whatever the user has: a folder, a zip, or files, split or combined.

A file is recognised by its columns, and by its name only where columns can't decide. Diagnoses and
prescriptions can have the same columns, so a file that could be either is never guessed at.
"""

import csv
import re
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .lines import read_lines

TABLES = {
    "patients": ["Id", "BIRTHDATE", "DEATHDATE", "GENDER"],
    "conditions": ["START", "STOP", "PATIENT", "CODE", "DESCRIPTION"],
    "medications": ["START", "STOP", "PATIENT", "CODE", "DESCRIPTION"],
    "observations": ["DATE", "PATIENT", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"],
}

# Other spellings of a column, compared without case, spaces or punctuation.
ALIASES = {
    "patientid": "PATIENT", "dob": "BIRTHDATE", "dateofbirth": "BIRTHDATE",
    "dateofdeath": "DEATHDATE", "sex": "GENDER", "unit": "UNITS",
}
# Words that name a table, in a file name or in a column that labels each row.
WORDS = {
    "patient": "patients", "condition": "conditions", "diagnos": "conditions",
    "medication": "medications", "prescription": "medications", "drug": "medications",
    "observation": "observations", "lab": "observations",
}
LABEL_COLUMNS = {"TABLE", "TABLENAME", "RECORD", "RECORDTYPE", "FILE", "SOURCEFILE"}
# Other files that come with the same kind of export. No question here needs them.
NOT_NEEDED = ("allerg", "careplan", "claim", "device", "encounter", "imaging", "immunization",
              "organization", "payer", "procedure", "provider", "suppl")


class InputError(Exception):
    """The input can't be used at all."""


@dataclass
class Source:
    label: str          # the path the user would recognise
    path: Path
    delimiter: str
    header: list[str]   # standard column names, in file order
    table: str | None   # None means each row has to be sorted into a table


def find_sources(inputs, temp):
    """Return the files to read, and [(file, reason)] for the files left out."""
    sources, skipped = [], []
    for number, item in enumerate(inputs):
        for label, path in _csv_files(Path(item), Path(temp) / str(number), skipped):
            found = _recognise(label, path)
            if isinstance(found, Source):
                sources.append(found)
            else:
                skipped.append((label, found))
    labels = [source.label for source in sources]
    for index, source in enumerate(sources):
        if labels.count(source.label) > 1:
            source.label = f"{source.label} ({index + 1})"
    if not sources:
        raise InputError("no patient data was found in " + ", ".join(str(item) for item in inputs))
    return sources, skipped


def _csv_files(item, temp, skipped):
    if item.is_dir():
        # Look deeper only when the folder itself has no CSV files.
        files = sorted(p for p in item.iterdir() if _is_csv(p)) or sorted(
            p for p in item.rglob("*") if _is_csv(p))
        return [(p.relative_to(item).as_posix(), p) for p in files]
    if not item.is_file():
        raise InputError(f"{item} doesn't exist")
    if zipfile.is_zipfile(item):
        return _unzip(item, temp, skipped)
    return [(item.name, item)]


def _is_csv(path):
    path = Path(path)
    return path.suffix.lower() == ".csv" and not path.name.startswith(".")


def _unzip(item, temp, skipped):
    temp.mkdir()
    files = []
    try:
        with zipfile.ZipFile(item) as archive:
            members = [m for m in archive.infolist() if not m.is_dir() and "__MACOSX" not in m.filename]
            if sum(m.file_size for m in members) > shutil.disk_usage(temp).free:
                raise InputError(f"{item.name} needs more disk space than is free")
            for number, member in enumerate(members):
                if not _is_csv(member.filename):
                    skipped.append((member.filename, "it is not a CSV file"))
                    continue
                # Saved under a number, so a path inside the zip can't choose where it lands.
                path = temp / f"{number}.csv"
                with archive.open(member) as packed, open(path, "wb") as out:
                    shutil.copyfileobj(packed, out)
                files.append((member.filename, path))
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
        raise InputError(f"{item.name} is damaged or has a password") from None
    return files


def _recognise(label, path):
    """Return a Source, or the reason the file isn't used."""
    delimiter, header = _read_header(path)
    if len(set(header)) < len(header):
        raise InputError(f"{label} has two columns with the same meaning")

    stem = Path(label).stem.lower()
    named = _tables_in(stem)
    if not named and stem.startswith(NOT_NEEDED):
        return "no question needs this kind of file"
    columns = set(header)
    if not columns & {"BIRTHDATE", "CODE"}:
        if len(named) == 1:
            raise InputError(f"{label} has no column {_absent(columns, *named)}")
        return "it has no patient records"

    has = {
        "patients": "BIRTHDATE" in columns,
        "events": {"START", "PATIENT", "CODE"} <= columns,
        "prescriptions": {"START", "PATIENT", "CODE", "DISPENSES"} <= columns,
        "observations": {"DATE", "PATIENT", "CODE", "VALUE"} <= columns,
    }
    combined = has["patients"] + has["events"] + has["observations"] > 1 or columns & LABEL_COLUMNS
    if len(named) == 1 and not combined:
        (table,) = named
        if table == "patients" and "PATIENT" in columns and "Id" not in columns:
            header = ["Id" if column == "PATIENT" else column for column in header]
        if absent := _absent(set(header), table):
            raise InputError(f"{label} has no column {absent}")
        return Source(label, path, delimiter, header, table)

    if has["events"] and not has["prescriptions"] and not columns & LABEL_COLUMNS:
        raise InputError(
            f"{label} could hold diagnoses or prescriptions. Put 'conditions' or 'medications' in its "
            "file name, or add a TABLE column that says which each row is")
    if not (has["patients"] or has["events"] or has["observations"]):
        return "its columns don't match patients, diagnoses, prescriptions or lab results"
    return Source(label, path, delimiter, header, None)


def _tables_in(text):
    """Tables a name mentions. 'patient_conditions' is about conditions, not patients."""
    found = {table for word, table in WORDS.items() if re.search(rf"(?<![a-z]){word}", text)}
    return found - {"patients"} or found


def _absent(columns, table):
    return ", ".join(column for column in TABLES[table] if column not in columns)


def _read_header(path):
    line = next(read_lines(path), (b"", False))[0].decode()
    delimiter = max(",;\t|", key=line.count)
    header = [_standard(column) for column in next(csv.reader([line], delimiter=delimiter), [])]
    return delimiter, header


def _standard(column):
    plain = re.sub(r"[^a-z0-9]", "", column.lower())
    if plain == "id":
        return "Id"
    return ALIASES.get(plain) or (plain.upper() if plain else column)
