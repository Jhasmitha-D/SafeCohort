"""Turn a prescription description into its generic ingredients, and check the result.

'24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet' -> 'metformin'
Combinations list every ingredient in alphabetical order: 'acetaminophen / oxycodone'.
"""

import csv
import re
from pathlib import Path

from .rules import count_rows

# Every ingredient we have checked. A name outside this list is never trusted on its own.
KNOWN = set((Path(__file__).parent / "ingredients.txt").read_text(encoding="utf-8").split("\n")) - {""}

# Brand names carry no ingredient in their description, so they need a lookup.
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

# Spelling and naming variants of the same ingredient.
ALIASES = {
    "alendronic acid": "alendronate",
    "clavulanate": "clavulanic acid",
    "insulin human isophane": "insulin isophane",
    "regular insulin human": "insulin regular",
    "nitrofurantoin macrocrystals": "nitrofurantoin",
}

# Salts and release forms don't change the ingredient. Where the salt is the drug, the name is kept whole.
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
    # A slash between words separates ingredients. A slash in 'mg/ml' does not.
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


def name_drugs(found, own):
    """Name each (code, description), and say how the name was confirmed.

    A new name is confirmed by another product with the same drug code, or by the user's own list.
    Anything else keeps the name as written and is marked as unconfirmed. It is never guessed.
    Returns [(code, description, name, how)] and [(name, ingredient, why the entry isn't used)].
    """
    read = [(code, description, generic_name(description)) for code, description in found]
    by_code = {}
    for code, _, name in read:
        if is_known(name):
            by_code.setdefault(code.strip(), set()).add(name)
    # A code used for two different drugs proves nothing.
    by_code = {code: names.pop() for code, names in by_code.items() if len(names) == 1}

    refused = {}
    for name, ingredient in own.items():
        if any(part not in KNOWN and own.get(part) != part for part in ingredient.split(" / ")):
            refused[name] = "it is not a known ingredient. If it is right, add a line for it alone"
    for code, _, name in read:
        if name in own and by_code.get(code.strip(), own[name]) != own[name]:
            refused[name] = f"the drug code says {by_code[code.strip()]}"

    named = []
    for code, description, name in read:
        how = "read"
        if not is_known(name):
            if code.strip() in by_code:
                name, how = by_code[code.strip()], "name_from_code"
            elif name in own and name not in refused:
                name, how = own[name], "name_from_list"
            else:
                how = "name_unconfirmed"
        named.append((code, description, name, how))
    return named, [(name, own[name], why) for name, why in sorted(refused.items())]


def load_own_names(path):
    """Read the user's list, a CSV with the columns name and ingredient."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = csv.DictReader(f)
        if not {"name", "ingredient"} <= set(rows.fieldnames or []):
            raise ValueError(f"{path} needs the columns name and ingredient")
        own = {}
        for row in rows:
            name = generic_name(row["name"] or "")
            ingredient = " / ".join(sorted(part.strip() for part in (row["ingredient"] or "").lower().split("/")))
            if not name or not ingredient:
                raise ValueError(f"{path}, line {rows.line_num}: the name or the ingredient is blank")
            if own.setdefault(name, ingredient) != ingredient:
                raise ValueError(f"{path}, line {rows.line_num}: {name} is listed with two ingredients")
    return own


def name_prescriptions(con, own):
    """Give every prescription a generic name, and list the names nobody has confirmed."""
    # A blank description can't name a drug, so fall back to another row with the same code.
    con.execute(
        """UPDATE staged_medications s SET DESCRIPTION = coalesce(
               (SELECT min(DESCRIPTION) FROM raw_medications r WHERE r.CODE = s.CODE), 'unknown')
           WHERE DESCRIPTION IS NULL"""
    )
    found = con.execute(
        "SELECT DISTINCT CODE, DESCRIPTION FROM staged_medications WHERE rule IS NULL ORDER BY ALL").fetchall()
    con.execute("CREATE TEMP TABLE drug_names (CODE VARCHAR, DESCRIPTION VARCHAR, generic_name VARCHAR, how VARCHAR)")
    drugs, refused = name_drugs(found, own)
    if drugs:
        con.executemany("INSERT INTO drug_names VALUES (?, ?, ?, ?)", drugs)
    named = "FROM staged_medications JOIN drug_names USING (CODE, DESCRIPTION) WHERE rule IS NULL"
    count_rows(con, "medications", "generic_name", "changed", f"SELECT count(*) {named} AND DESCRIPTION <> generic_name")
    for how, action in [("name_from_code", "changed"), ("name_from_list", "changed"), ("name_unconfirmed", "flagged")]:
        count_rows(con, "medications", how, action, f"SELECT count(*) {named} AND how = '{how}'")
    con.execute(
        f"""INSERT INTO unconfirmed_drugs
            SELECT trim(CODE), DESCRIPTION, generic_name, count(*) {named} AND how = 'name_unconfirmed'
            GROUP BY ALL ORDER BY count(*) DESC, DESCRIPTION""")
    return refused
