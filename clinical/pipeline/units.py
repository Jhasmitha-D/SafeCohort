"""Unit rules: one unit per lab test."""

UNIT_ALIASES = {"[iU]/L": "U/L", "IU/L": "U/L", "mL/min/{1.73_m2}": "mL/min/1.73m2", "null": None}

STANDARD_UNITS = {"4548-4": "%", "10834-0": "g/dL", "2885-2": "g/dL", "33914-3": "mL/min/1.73m2"}

CONVERSIONS = {
    ("4548-4", "mmol/mol"): (0.09148, 2.152),
    ("2885-2", "g/L"): (0.1, 0),
    ("33914-3", "mL/min"): (1, 0),
    ("10834-0", "g/L"): (1, 0),
}

PLAUSIBLE = {
    "4548-4": ("HbA1c", 2, 20),
    "2339-0": ("glucose", 10, 2000),
    "2345-7": ("glucose", 10, 2000),
    "8302-2": ("height", 20, 272),
    "29463-7": ("weight", 0.3, 640),
    "39156-5": ("body mass index", 5, 200),
    "8480-6": ("systolic blood pressure", 30, 370),
    "8462-4": ("diastolic blood pressure", 10, 360),
    "8867-4": ("heart rate", 10, 400),
    "9279-1": ("respiratory rate", 1, 120),
    "8310-5": ("body temperature", 13, 47),
    "2708-6": ("oxygen saturation", 10, 100),
    "2093-3": ("total cholesterol", 10, 2000),
    "18262-6": ("LDL cholesterol", 0, 1500),
    "2085-9": ("HDL cholesterol", 0, 300),
    "2571-8": ("triglycerides", 5, 20000),
    "38483-4": ("creatinine", 0.05, 100),
    "2160-0": ("creatinine", 0.05, 100),
    "33914-3": ("eGFR", 0, 250),
    "6298-4": ("potassium", 1, 15),
    "2823-3": ("potassium", 1, 15),
    "2947-0": ("sodium", 80, 220),
    "2951-2": ("sodium", 80, 220),
    "49765-1": ("calcium", 2, 30),
    "17861-6": ("calcium", 2, 30),
    "718-7": ("hemoglobin", 1, 30),
    "4544-3": ("hematocrit", 3, 80),
    "2885-2": ("total protein", 1, 20),
    "1751-7": ("albumin", 0.5, 10),
    "10834-0": ("globulin", 0.1, 15),
}

MISLABELLED = [("2885-2", 20, 0.1)]
