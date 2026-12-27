-- Clean, de-identified store. The pipeline writes it; the query API only reads it.
-- patient_id is a made-up ID. Dates are shifted per patient, so only gaps between
-- one patient's dates are meaningful. Ages are computed from the original calendar
-- dates before shifting, because shifting can move an event across a birthday.
-- No birth date is stored. Ages of 90 and over are stored as 90.

CREATE TABLE patients (
    patient_id VARCHAR PRIMARY KEY,
    gender     VARCHAR
);

CREATE TABLE conditions (
    patient_id   VARCHAR NOT NULL REFERENCES patients,
    code         VARCHAR NOT NULL,  -- SNOMED
    description  VARCHAR,
    start_date   DATE NOT NULL,
    stop_date    DATE,
    age_at_start INTEGER
);

CREATE TABLE medications (
    patient_id   VARCHAR NOT NULL REFERENCES patients,
    code         VARCHAR NOT NULL,  -- RxNorm
    description  VARCHAR,
    generic_name VARCHAR NOT NULL,  -- lower case, e.g. 'metformin'
    start_date   DATE NOT NULL,
    stop_date    DATE,
    age_at_start INTEGER
);

CREATE TABLE observations (
    patient_id  VARCHAR NOT NULL REFERENCES patients,
    code        VARCHAR NOT NULL,   -- LOINC
    description VARCHAR,
    obs_date    DATE NOT NULL,
    value_num   DOUBLE,             -- NULL when the result is text
    value_text  VARCHAR,
    unit        VARCHAR,            -- one unit per code
    age_at_obs  INTEGER
);

-- Removed rows. Never holds raw values, names or original IDs.
CREATE TABLE rejected_rows (
    source_file VARCHAR NOT NULL,
    row_number  BIGINT NOT NULL,    -- line in the file, not counting the header
    rule        VARCHAR NOT NULL,
    reason      VARCHAR NOT NULL
);

-- Rows affected by every rule, including rules that keep the row.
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
    unique_patients BIGINT NOT NULL    -- patients nobody else matches
);

-- What happened to every row of every file. Repeats lose nothing, because one copy is kept.
CREATE TABLE input_files (
    source_file VARCHAR NOT NULL,
    rows_read   BIGINT NOT NULL,
    repaired    BIGINT NOT NULL,
    repeated    BIGINT NOT NULL DEFAULT 0,
    lost        BIGINT NOT NULL DEFAULT 0
);
