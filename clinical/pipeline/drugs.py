"""Turn a prescription description into its generic ingredients, and check the result."""

import csv
import re
from pathlib import Path

from .rules import log_rule

KNOWN = set((Path(__file__).parent / "ingredients.txt").read_text(encoding="utf-8").split("\n")) - {
    ""
}

BRANDS = {
    "glucophage": "metformin",
    "lipitor": "atorvastatin",
    "zocor": "simvastatin",
    "plavix": "clopidogrel",
    "coumadin": "warfarin",
    "norvasc": "amlodipine",
    "zestril": "lisinopril",
    "tylenol": "acetaminophen",
    "advil": "ibuprofen",
    "aleve": "naproxen",
    "camila": "norethindrone",
    "errin": "norethindrone",
    "jolivette": "norethindrone",
    "estrostep fe": "ethinyl estradiol / norethindrone",
    "kyleena": "levonorgestrel",
    "liletta": "levonorgestrel",
    "mirena": "levonorgestrel",
    "levora": "ethinyl estradiol / levonorgestrel",
    "seasonique": "ethinyl estradiol / levonorgestrel",
    "natazia": "dienogest / estradiol",
    "norinyl": "mestranol / norethindrone",
    "nuvaring": "ethinyl estradiol / etonogestrel",
    "ortho tri-cyclen": "ethinyl estradiol / norgestimate",
    "trinessa": "ethinyl estradiol / norgestimate",
    "yaz": "drospirenone / ethinyl estradiol",
    "verzenio": "abemaciclib",
    "pulmozyme": "dornase alfa",
}

ALIASES = {
    "alendronic acid": "alendronate",
    "clavulanate": "clavulanic acid",
    "insulin human isophane": "insulin isophane",
    "regular insulin human": "insulin regular",
    "nitrofurantoin macrocrystals": "nitrofurantoin",
}

KEEP_WHOLE = {"sodium chloride", "potassium chloride", "ferrous sulfate", "calcium carbonate"}
SALTS = (
    r"\b(hydrochloride|hydrocholoride|hydrobromide|sulfate|sodium|potassium|acetate|succinate|"
    r"bitartrate|maleate|propionate|bromide|monohydrate|modified|porcine|"
    r"hcl|hbr|mesylate|besylate|tartrate|fumarate|phosphate|citrate|er|xr|sr|dr|xl)\b"
)
PREFIX = r"^(nda\d+\s+|abuse-deterrent\s+|\d+(\.\d+)?\s*(ml|hr|actuat)\s+)+"
STRENGTH = r"\s+\d[\d.]*\s*(mg|ml|mcg|unt|meq|day)\b.*$"
FORM = r"\b(transdermal|oral|topical|injection|injectable|tablet|capsule|patch|cream|solution)\b.*$"


def generic_name(description):
    text = " ".join(description.lower().split())
    for brand, generic in BRANDS.items():
        if re.match(rf"{re.escape(brand)}\b", text):
            return generic
    text = re.sub(r"\[.*?\]", "", text)
    parts = re.split(r"\s+/\s+|(?<=[a-z]{4})/(?=[a-z]{4})", text)
    names = {_ingredient(part) for part in parts}
    return " / ".join(sorted(names - {""})) or text.strip()


def _ingredient(text):
    text = re.sub(PREFIX, "", text.strip())
    text = re.sub(STRENGTH, "", text)
    text = re.sub(FORM, "", text).strip()
    if text not in KEEP_WHOLE:
        text = " ".join(re.sub(SALTS, "", text).split()) or text
    return ALIASES.get(text, text)


def is_known(name):
    return set(name.split(" / ")) <= KNOWN


def name_drugs(found, own_names):
    """Name each (code, description), and say how the name was confirmed. It is never guessed."""
    read = [(code, description, generic_name(description)) for code, description in found]
    by_code = _names_by_code(read)
    refused = _refuse_entries(read, by_code, own_names)
    named = []
    for code, description, name in read:
        how = "read"
        if not is_known(name):
            if code.strip() in by_code:
                name, how = by_code[code.strip()], "name_from_code"
            elif name in own_names and name not in refused:
                name, how = own_names[name], "name_from_list"
            else:
                how = "name_unconfirmed"
        named.append((code, description, name, how))
    return named, [(name, own_names[name], why) for name, why in sorted(refused.items())]


def _names_by_code(read):
    """The known name of each drug code. A code used for two different drugs proves nothing."""
    names_of = {}
    for code, _, name in read:
        if is_known(name):
            names_of.setdefault(code.strip(), set()).add(name)
    return {code: names.pop() for code, names in names_of.items() if len(names) == 1}


def _refuse_entries(read, by_code, own_names):
    """Entries of the user's list that can't be right, with the reason."""
    refused = {}
    for name, ingredient in own_names.items():
        for part in ingredient.split(" / "):
            if part not in KNOWN and own_names.get(part) != part:
                refused[name] = (
                    "it is not a known ingredient. If it is right, add a line for it alone"
                )
    for code, _, name in read:
        if name in own_names and by_code.get(code.strip(), own_names[name]) != own_names[name]:
            refused[name] = f"the drug code says {by_code[code.strip()]}"
    return refused


def load_own_names(path):
    own_names = {}
    with open(path, newline="", encoding="utf-8-sig") as file:
        rows = csv.DictReader(file)
        if not {"name", "ingredient"} <= set(rows.fieldnames or []):
            raise ValueError(f"{path} needs the columns name and ingredient")
        for row in rows:
            place = f"{path}, line {rows.line_num}"
            name = generic_name(row["name"] or "")
            parts = (row["ingredient"] or "").lower().split("/")
            ingredient = " / ".join(sorted(part.strip() for part in parts))
            if not name or not ingredient:
                raise ValueError(f"{place}: the name or the ingredient is blank")
            if own_names.setdefault(name, ingredient) != ingredient:
                raise ValueError(f"{place}: {name} is listed with two ingredients")
    return own_names


def name_prescriptions(connection, own_names):
    """Give every prescription a generic name, and list the names nobody has confirmed."""
    _fill_blank_descriptions(connection)
    found = connection.execute(
        """
        SELECT DISTINCT CODE, DESCRIPTION
        FROM staged_medications
        WHERE rule IS NULL
        ORDER BY ALL
        """
    ).fetchall()
    drugs, refused = name_drugs(found, own_names)
    connection.execute(
        """
        CREATE TEMP TABLE drug_names (
            CODE VARCHAR, DESCRIPTION VARCHAR, generic_name VARCHAR, how VARCHAR
        )
        """
    )
    if drugs:
        connection.executemany("INSERT INTO drug_names VALUES (?, ?, ?, ?)", drugs)
    _count_named(connection)
    connection.execute(
        """
        INSERT INTO unconfirmed_drugs
        SELECT trim(CODE), DESCRIPTION, generic_name, count(*)
        FROM staged_medications JOIN drug_names USING (CODE, DESCRIPTION)
        WHERE rule IS NULL AND how = 'name_unconfirmed'
        GROUP BY ALL
        ORDER BY count(*) DESC, DESCRIPTION
        """
    )
    return refused


def _fill_blank_descriptions(connection):
    """A blank description can't name a drug, so use one from another row with the same code."""
    connection.execute(
        """
        UPDATE staged_medications AS staged
        SET DESCRIPTION = coalesce(
            (SELECT min(DESCRIPTION) FROM raw_medications AS raw WHERE raw.CODE = staged.CODE),
            'unknown'
        )
        WHERE DESCRIPTION IS NULL
        """
    )


def _count_named(connection):
    for rule, action, test in [
        ("generic_name", "changed", "DESCRIPTION <> generic_name"),
        ("name_from_code", "changed", "how = 'name_from_code'"),
        ("name_from_list", "changed", "how = 'name_from_list'"),
        ("name_unconfirmed", "flagged", "how = 'name_unconfirmed'"),
    ]:
        rows = connection.execute(
            f"""
            SELECT count(*)
            FROM staged_medications JOIN drug_names USING (CODE, DESCRIPTION)
            WHERE rule IS NULL AND {test}
            """
        ).fetchone()[0]
        log_rule(connection, "medications", rule, action, rows)
