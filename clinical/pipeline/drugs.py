"""Turn a prescription description into its generic ingredients.

'24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet' -> 'metformin'
Combinations list every ingredient in alphabetical order: 'acetaminophen / oxycodone'.
"""

import re

# Brand names carry no ingredient in their description, so they need a lookup.
BRANDS = {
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

# Salts don't change the ingredient. Where the salt is the drug, the name is kept whole.
KEEP_WHOLE = {"sodium chloride", "ferrous sulfate", "calcium carbonate"}
SALTS = (
    r"\b(hydrochloride|hydrocholoride|hydrobromide|sulfate|sodium|potassium|acetate|succinate|"
    r"bitartrate|maleate|propionate|bromide|monohydrate|modified|porcine)\b"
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
