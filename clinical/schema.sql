-- Clean, de-identified store. The pipeline writes it; the query API only reads it.
-- Every column ending in _id holds a stable made-up ID: the same original always gets the same one.
-- Dates are shifted per patient, so only gaps between one patient's dates are meaningful. Ages are computed from the original calendar
-- dates before shifting, because shifting can move an event across a birthday.
-- No birth date is stored, and ages of 90 and over are stored as 90. The gaps between dates can still
-- suggest a higher age, which is one more reason to keep this store private.

CREATE TABLE patients (
    patient_id    VARCHAR PRIMARY KEY,
    name_id       VARCHAR,          -- full name, maiden name included
    address_id    VARCHAR,          -- street, city, county, zip and coordinates
    birthplace_id VARCHAR,
    ssn_id        VARCHAR,
    license_id    VARCHAR,
    passport_id   VARCHAR,
    gender        VARCHAR
);

CREATE TABLE conditions (
    patient_id   VARCHAR NOT NULL REFERENCES patients,
    encounter_id VARCHAR,
    code         VARCHAR NOT NULL,  -- SNOMED
    description  VARCHAR,
    start_date   DATE NOT NULL,
    stop_date    DATE,
    age_at_start INTEGER
);

CREATE TABLE medications (
    patient_id   VARCHAR NOT NULL REFERENCES patients,
    encounter_id VARCHAR,
    payer_id     VARCHAR,
    code         VARCHAR NOT NULL,  -- RxNorm
    description  VARCHAR,
    generic_name VARCHAR NOT NULL,  -- lower case, e.g. 'metformin'
    start_date   DATE NOT NULL,
    stop_date    DATE,
    age_at_start INTEGER
);

CREATE TABLE observations (
    patient_id   VARCHAR NOT NULL REFERENCES patients,
    encounter_id VARCHAR,
    code         VARCHAR NOT NULL,  -- LOINC
    description  VARCHAR,
    obs_date     DATE NOT NULL,
    value_num    DOUBLE,            -- NULL when the result is text
    value_text   VARCHAR,
    unit         VARCHAR,           -- one unit per code
    age_at_obs   INTEGER
);

-- Removed rows. Never holds raw values, names or original IDs.
CREATE TABLE rejected_rows (
    source_file VARCHAR NOT NULL,
    row_number  BIGINT NOT NULL,    -- line in the file, not counting the header
    rule        VARCHAR NOT NULL,
    reason      VARCHAR NOT NULL
);

-- Rows affected by every rule, including rules that keep the row and rules that found nothing.
CREATE TABLE rule_counts (
    source_file VARCHAR NOT NULL,
    rule        VARCHAR NOT NULL,
    action      VARCHAR NOT NULL,   -- 'removed', 'changed' or 'flagged' (kept as is)
    row_count   BIGINT NOT NULL
);

-- How many patients one set of known details would single out, before and after.
CREATE TABLE privacy_risk (
    dataset         VARCHAR NOT NULL,  -- 'raw files' or 'this store'
    known_details   VARCHAR NOT NULL,
    patients        BIGINT NOT NULL,
    unique_patients BIGINT             -- patients nobody else matches. NULL means under 10
);

-- What happened to every row of every file. Repeats lose nothing, because one copy is kept.
CREATE TABLE input_files (
    source_file VARCHAR NOT NULL,
    rows_read   BIGINT NOT NULL,
    repaired    BIGINT NOT NULL,
    repeated    BIGINT NOT NULL DEFAULT 0,
    lost        BIGINT NOT NULL DEFAULT 0
);

-- Changes when the patient data does, so an answered query is only held against the same data.
CREATE TABLE dataset (dataset_id VARCHAR NOT NULL);

-- One row, 'holds' or 'sensitive': whether other reasonable cleaning choices would change the answer to
-- the research question. The other counts are never stored. Empty when that answer can't be released.
CREATE TABLE answer_check (label VARCHAR NOT NULL);

-- Drug names that neither the known ingredients, the drug code nor the user's own list confirms.
CREATE TABLE unconfirmed_drugs (
    code         VARCHAR NOT NULL,
    description  VARCHAR NOT NULL,
    generic_name VARCHAR NOT NULL,  -- as read from the description
    row_count    BIGINT NOT NULL
);
