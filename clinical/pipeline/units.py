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

# code: (lowest, highest) believable value in the standard unit. The limits are wide, so they catch
# typing mistakes and wrong units, not results that are only unusual.
PLAUSIBLE = {
    "4548-4": (2, 20),       # HbA1c
    "2339-0": (10, 2000),    # glucose
    "2345-7": (10, 2000),    # glucose
    "8302-2": (20, 272),     # height
    "29463-7": (0.3, 640),   # weight
    "39156-5": (5, 200),     # body mass index
    "8480-6": (30, 370),     # systolic blood pressure
    "8462-4": (10, 360),     # diastolic blood pressure
    "8867-4": (10, 400),     # heart rate
    "9279-1": (1, 120),      # respiratory rate
    "8310-5": (13, 47),      # body temperature
    "2708-6": (10, 100),     # oxygen saturation
    "2093-3": (10, 2000),    # total cholesterol
    "18262-6": (0, 1500),    # LDL cholesterol
    "2085-9": (0, 300),      # HDL cholesterol
    "2571-8": (5, 20000),    # triglycerides
    "38483-4": (0.05, 100),  # creatinine
    "2160-0": (0.05, 100),   # creatinine
    "33914-3": (0, 250),     # eGFR
    "6298-4": (1, 15),       # potassium
    "2823-3": (1, 15),       # potassium
    "2947-0": (80, 220),     # sodium
    "2951-2": (80, 220),     # sodium
    "49765-1": (2, 30),      # calcium
    "17861-6": (2, 30),      # calcium
    "718-7": (1, 30),        # hemoglobin
    "4544-3": (3, 80),       # hematocrit
    "2885-2": (1, 20),       # total protein
    "1751-7": (0.5, 10),     # albumin
    "10834-0": (0.1, 15),    # globulin
}

# (code, above this value, multiply by). Values labelled with the standard unit that can only
# be in another one. Total protein of 60 to 80 'g/dL' is impossible, and normal in g/L.
MISLABELLED = [("2885-2", 20, 0.1)]
