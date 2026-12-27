# SafeCohort

Turns raw patient CSV files into one clean, de-identified dataset, and answers count questions about
it without revealing anyone.

## Run it

Needs Python 3.11 or newer.

```
pip install -e ".[dev]"
python -m clinical PATH_TO_DATA
```

`PATH_TO_DATA` can be the zip, a folder, or one or more CSV files. A table may be split over several
files, or all tables may sit in one CSV. Files are recognised by their columns. A file that could be
either diagnoses or prescriptions is not guessed at: the run asks for a clearer name.

The run writes `out/clinical.duckdb` in under half a minute on the full dataset. It prints how each
file was read, how many rows were repaired or lost, how many rows each rule touched, the privacy risk,
and the answer to the research question. If a rejected row could have changed that answer, a warning
is printed beside it.

The first run makes `clinical.key`, the secret behind the made-up IDs. Never share or commit it.
With the same key, the same patient always gets the same made-up ID.

```
python -m clinical.demo PATH_TO_DATA                # the answer with 14 bad rows added, then attacks
python -m clinical.query --uploads                  # page and count API on localhost:8000
python -m clinical.query --api-only                 # only the API, with documentation to try it in
python -m clinical.live                             # public demo, needs no dataset
python scripts/verify_answer.py PATH_TO_DATA_FOLDER # second, independent answer
python -m pytest                                    # all tests, including the bad inputs
```

With `--uploads`, the page can also load a dataset: drop in the zip or CSVs, see what was repaired or
rejected, then ask questions. That server only listens on your own computer, and the raw files are
deleted after each run. The public site never has uploads.

**New drug names.** A name outside our checked list (`clinical/pipeline/ingredients.txt`) is confirmed
when its drug code belongs to a drug we know. Any other is listed after the run with its code and row
count, and never guessed. Someone who knows drugs can add it to `drug_names.csv`, which every later run
reads. An entry is refused if a drug code contradicts it, or if the ingredient itself is unknown.

```
name,ingredient
glucofage xr,metformin
```

**Does the answer depend on our cleaning?** The research question is answered again under six other
reasonable cleaning choices, such as keeping only the lowest of conflicting results. The answer then says
"holds" or "sensitive", and never the other counts. [PRIVACY.md](clinical/query/PRIVACY.md) defines both.

**When there is no count.** Every error has a fixed `error` code for programs and a `message` for people.
Most also say why, and what to try. The API documentation (`--api-only`) shows an example of each.

| Status | `error` | Meaning |
|---|---|---|
| 403 | `count_refused` | Too few patients, or too close to earlier answers. The reply lists both and never says which |
| 404 | `unknown_term` | No such code, or a rare one. Suggests close matches from the public list |
| 409 | `no_data` | No dataset is loaded |
| 413 | `query_too_long` | Over 10,000 bytes |
| 422 | `invalid_query` | Lists each field to fix |
| 429 | `too_many_queries` | Over 60 a minute from one visitor, or 600 from all |

`/status` shows whether each part of a running server works. The live demo uses the port in the `PORT`
variable, or 8000.

**Test data.** Nothing from the dataset is in this repository. The demo makes its bad rows from the
dataset at run time. The live site has no dataset, so its 3,000 patients are drawn from percentages and
typical lab values of large groups in the dataset (`clinical/sample_profile.json`). Its answer is 15,
not the real 66. Unit tests use short hand-written rows with the dataset's codes and units.

The design, its limits and the AI log are in [WRITEUP.md](WRITEUP.md).

## Cleaning rules

Rows are counts on the supplied dataset. Every run lists every rule, even at 0.

| Case | What we do | Why | Rows |
|---|---|---|---|
| Quote never closed, blank cells at the end, old text encoding | Repair and count | The columns still line up | 0 |
| Line with the wrong number of columns | Reject | Fixing it would need a guess | 0 |
| Blank patient, code, date or result | Reject | The record can't be used or placed | 0 |
| Patient not in the patient table | Reject | Age and identity can't be checked | 0 |
| Unreadable, before-birth or future date | Reject, even for a diagnosis that would count | Guessing a date could change an answer | 0 |
| Timestamps | Keep the calendar date as written | The question is asked in days | 1,850,255 |
| Dates in other formats | Rewrite as year-month-day | One format everywhere | 0 |
| 03/04/2020, where either order works | Use the order of the other dates in that file, else reject | A wrong guess moves the date by months | 0 |
| Drug names | Reduce to generic ingredients | Brands and strengths hide the same drug | 371,117 |
| Drug name we don't know | Use its drug code, else your list, else flag it | A wrong ingredient gives a wrong count | 0 |
| Code saved as 44054006.0 by a spreadsheet | Drop the `.0` | It is the same code | 0 |
| Same patient listed twice, same birth date | Keep the first | Only the details differ | 0 |
| Same patient listed with two birth dates | Reject both, and warn | No age can be trusted | 0 |
| Same patient, time, code, value and unit again | Keep the first | It is the same event, even if the billing differs | 1,364 |
| Same patient, time and code, different value | Keep all, flag | We can't tell which one is right | 2,146 |
| Blank stop date | Keep, flag | Still ongoing, or not recorded | 33,826 |
| Stop date before start date | Blank the stop, keep the start | The start is still usable | 70 |
| Record after the death date | Keep, flag | Mostly death certificates, filed days later | 2,222 |
| Blank encounter | Keep, flag | No count needs it | 69,531 |
| Lab type blank or wrong, on a test that holds numbers | Read it as a number | The label is wrong, not the result | 0 |
| Another spelling of the same unit | Rename | The value is unchanged | 44,607 |
| Total protein of 60 to 80 g/dL | Divide by 10 | Impossible in g/dL and normal in g/L | 12,773 |
| HbA1c in mmol/mol | Convert to % | Standard published formula | 0 |
| Any other unit, or a value outside the believable range | Reject | We don't guess | 0 |
| Images and waveforms in ECG rows | Keep the row, drop the content | Can't be counted, and an ECG can identify someone | 2,144 |
| Name, address, ID, date or phone number in free text | Replace the text with `[removed]` | It could identify someone | 0 |

Every rejected row is in the `rejected_rows` table with its file, row number and reason, but never
its content. Totals per rule are in `rule_counts`, and per file in `input_files`.

## Privacy

- Patient, name, address, birthplace, SSN, licence, passport, encounter and payer details each become a
  made-up ID from a keyed hash. The same original always gets the same made-up ID.
- All of a patient's dates move back by the same secret number of days, from 1 to 365.
- Ages are worked out on the real dates before shifting, because a shift can move an event across a
  birthday. No birth date is stored, and ages of 90 or more are stored as 90. Every gap between a patient's
  dates stays exact, so the gaps can still suggest an age over 90. That is one reason the store stays private.
- Identifying text is removed from notes and descriptions. The finished store is then searched again,
  and one match stops the run with nothing written.
- Counts are limited as explained in [clinical/query/PRIVACY.md](clinical/query/PRIVACY.md).

Data source: Coherent Data Set, MITRE, CC BY 4.0. All patients are synthetic. The data isn't in this repository.
