"""Unit rules: one unit per lab test.

Every rule is data, so adding a test or a unit means adding a line here.
"""

# Different spellings of the same unit.
UNIT_ALIASES = {
    "[iU]/L": "U/L",
    "IU/L": "U/L",
    "mL/min/{1.73_m2}": "mL/min/1.73m2",
    "null": None,
}

# code: the unit we store. Any other test uses its most common unit in the loaded data.
STANDARD_UNITS = {
    "4548-4": "%",               # HbA1c
    "10834-0": "g/dL",           # globulin
    "2885-2": "g/dL",            # total protein
    "33914-3": "mL/min/1.73m2",  # eGFR
}

# (code, unit in the file): (multiply by, add), giving the standard unit.
CONVERSIONS = {
    ("4548-4", "mmol/mol"): (0.09148, 2.152),  # IFCC to NGSP master equation
    ("2885-2", "g/L"): (0.1, 0),
    # eGFR is defined per 1.73 m2, so the shorter label means the same thing.
    ("33914-3", "mL/min"): (1, 0),
    # The file says g/L, but 2.0 to 3.5 is the normal globulin range in g/dL.
    # In g/L it would be a tenth of normal for every patient, so only the label is wrong.
    ("10834-0", "g/L"): (1, 0),
}

# code: (lowest, highest) believable value in the standard unit.
PLAUSIBLE = {
    "4548-4": (2, 20),
}

# (code, above this value, multiply by). Values labelled with the standard unit that can only
# be in another one. Total protein of 60 to 80 'g/dL' is impossible, and normal in g/L.
MISLABELLED = [("2885-2", 20, 0.1)]
