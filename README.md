# SafeCohort

Turns four raw patient CSV files into one clean, de-identified dataset, and answers count
questions about it without revealing anyone.

## Run it

Needs Python 3.11 or newer.

```
pip install -e ".[dev]"
python -m clinical PATH_TO_DATA_FOLDER
```

On Windows, with the zip in Downloads and this folder beside it:

```
Expand-Archive ..\coherent-clinical-data-csv.zip -DestinationPath ..
python -m clinical ..\coherent-clinical-data-csv
```

The folder must hold `patients.csv`, `conditions.csv`, `medications.csv` and `observations.csv`.
The run writes `out/clinical.duckdb`, prints how many rows each rule touched, scores the privacy risk, and answers the
research question. It takes seconds on the full dataset.

The first run makes `clinical.key`, the secret behind the made-up IDs. Never share or commit it.
With the same key, the same patient always gets the same made-up ID.

```
python -m clinical.demo                                      # bad inputs and attacks, on made-up patients
python -m clinical.query out/clinical.duckdb                 # web page and count API on localhost:8000
python -m clinical.live                                      # public demo on 300 made-up patients
python scripts/verify_answer.py PATH_TO_DATA_FOLDER          # second, independent answer
python -m pytest                                             # all tests, including the bad inputs
```

The design, its limits and the AI log are in [WRITEUP.md](WRITEUP.md).

The live demo never uses the real data, so its counts (120 for the research question) differ from the
real answer of 66. `python -m clinical.live` listens on the port in the `PORT` variable, or 8000.

While either server runs, `/status` shows whether each part works. Browsers get a page, scripts get JSON.

## Cleaning rules

| Case | What we do | Why |
|---|---|---|
| Blank patient, code, date or result | Reject | The record can't be used or placed |
| Patient not in `patients.csv` | Reject | Age and identity can't be checked |
| Unreadable, before-birth or future date | Reject | Guessing a date could change an answer |
| Dates and timestamps mixed | Keep the calendar date as written | The question is asked in days |
| Same patient, time, code, value and unit again | Keep the first | It is the same event, even if the billing details differ |
| Same patient, time and code, different value | Keep all, and count them | We can't tell which one is right |
| Stop date before start date | Blank the stop, keep the start | The start is still usable |
| Record after the death date | Keep, and count them | Mostly death certificates, filed days later |
| Unit is another spelling of the same unit | Rename | The value is unchanged |
| HbA1c in mmol/mol | Convert to % | Standard published formula |
| Total protein of 60 to 80 g/dL | Divide by 10 | Impossible in g/dL and normal in g/L |
| Globulin in g/L | Relabel as g/dL | The values are only normal in g/dL |
| Any other unit, or an HbA1c outside 2 to 20% | Reject | We don't guess |
| Images and waveforms in ECG rows | Keep the row, drop the content | Can't be counted, and an ECG can identify someone |

Every rejected row is in the `rejected_rows` table with its file, row number and reason, but never
its content. Totals per rule are in `rule_counts`.

## Privacy

- Patient IDs become made-up IDs from a keyed hash. Names, addresses and all other ID numbers are
  dropped, and that one made-up ID stands in for them.
- All of a patient's dates move back by the same secret number of days, from 1 to 365.
- Ages are worked out on the real dates before shifting, because a shift can move an event across a
  birthday. No birth date is stored, and ages of 90 or more are stored as 90.
- Before a store is released, its text is compared with every identifying value in the input. One
  match stops the run and nothing is written.
- Counts are limited as explained in [clinical/query/PRIVACY.md](clinical/query/PRIVACY.md).

Data source: Coherent Data Set, MITRE, CC BY 4.0. All patients are synthetic. The data isn't in this repository.
