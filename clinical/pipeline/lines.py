"""Check a CSV file line by line, so one broken row can never damage another."""

import codecs
import csv
import io
from collections import Counter, deque
from dataclasses import dataclass, field

REPAIRS = ("stray_quote", "extra_blank_cells", "odd_character")
MAX_LINE = 1_000_000
MAX_JOINED = 50


@dataclass
class Checked:
    good: int = 0
    bad: list[int] = field(default_factory=list)
    repaired: Counter = field(default_factory=Counter)


def read_lines(path):
    """Every line as UTF-8 without its ending, and whether it held odd characters."""
    with open(path, "rb") as file:
        start = file.read(4)
    if start.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        with open(path, encoding="utf-16", errors="replace") as file:
            for line in file:
                yield line.rstrip("\n").encode(), "\ufffd" in line
        return
    with open(path, "rb") as file:
        for number, chunk in enumerate(file):
            if number == 0:
                chunk = chunk.removeprefix(codecs.BOM_UTF8)
            for line in chunk.rstrip(b"\r\n").split(b"\r"):
                yield _tidy(line)


def _tidy(line):
    if line.isascii() and b"\0" not in line:
        return line, False
    try:
        return line.decode().replace("\0", "").encode(), b"\0" in line
    except UnicodeDecodeError:
        return line.decode("cp1252", "replace").replace("\0", "").encode(), True


def check(path, copy, delimiter, columns):
    """Write the usable rows to `copy`, each with its row number in front."""
    result, mark = Checked(), delimiter.encode()
    lines = enumerate(read_lines(path))
    next(lines, None)
    waiting = deque()

    def parse(text):
        try:
            rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True))
        except csv.Error:
            return None
        return rows[0] if len(rows) == 1 else None

    def is_record(line):
        if b'"' not in line:
            return line.count(mark) == columns - 1
        cells = parse(line.decode())
        return cells is not None and len(cells) == columns

    def join(line):
        """Follow a quoted cell over line breaks. Stop at a line that is a full record by itself."""
        text, used = line.decode(), []
        while len(used) < MAX_JOINED:
            item = waiting.popleft() if waiting else next(lines, None)
            if item is None:
                break
            used.append(item)
            if is_record(item[1][0]):
                break
            text += "\n" + item[1][0].decode()
            cells = parse(text)
            if cells and len(cells) == columns:
                return cells
        waiting.extendleft(reversed(used))
        return None

    def repair(line):
        """Return (cells, rule), or (None, None) when the right cells aren't certain."""
        cells = parse(line.decode())
        if cells is None:
            cells = join(line)
            if cells:
                return cells, None
            cells, rule = line.decode().replace('"', "").split(delimiter), "stray_quote"
        else:
            rule = None
        if len(cells) > columns and not any(cells[columns:]):
            cells, rule = cells[:columns], rule or "extra_blank_cells"
        return (cells, rule) if len(cells) == columns else (None, None)

    with open(copy, "w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out, delimiter=delimiter, lineterminator="\n")
        while True:
            item = waiting.popleft() if waiting else next(lines, None)
            if item is None:
                return result
            number, (line, odd) = item
            if not line.strip():
                continue
            rule = None
            if len(line) > MAX_LINE:
                cells = None
            elif b'"' not in line and line.count(mark) == columns - 1:
                cells = line
            else:
                cells, rule = repair(line)
            if cells is None:
                result.bad.append(number)
                continue
            result.good += 1
            if odd:
                result.repaired["odd_character"] += 1
            if rule:
                result.repaired[rule] += 1
            if cells is line:
                out.write(f"{number}{delimiter}{line.decode()}\n")
            else:
                writer.writerow([number, *cells])
