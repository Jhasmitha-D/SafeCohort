# SafeCohort

Researchers often need just one number: how many patients fit a study? SafeCohort turns raw patient
CSV files into one clean, de-identified dataset, then answers count questions about it without
revealing anyone. Everything runs on your own computer.

## Quick start

1. Install [Python 3.11 or newer](https://www.python.org/downloads/). On Windows, tick **Add
   python.exe to PATH**.
2. Get this folder: press **Code**, then **Download ZIP** on GitHub, and extract it. Or `git clone`
   it.
3. Start it:
   - **Windows:** double-click `start.bat`.
   - **Mac or Linux:** open a terminal in this folder and run `sh start.sh`.

   The first start takes about a minute, because it installs what it needs into this folder. Your
   browser then opens http://localhost:8000.
4. Unzip the dataset the hackathon supplied. It isn't in this repository. Under **Load a dataset**,
   press **Choose folder** and pick the unzipped folder, or drop it on the page. If the browser asks
   whether to upload the files, say yes: they only go to the program on your own computer. Then
   press **Clean and load**. It takes about half a minute.
5. Press **Research question**. With the supplied dataset the answer is **66**.

Keep the black window open while you use the page. Close it to stop.

Shortcut: drop the folder on `start.bat`, or run `sh start.sh PATH_TO_FOLDER`, to load the data and
open the page in one go. The zip works too, here and when dropped on the page.

### If something goes wrong

| What you see | What to do |
|---|---|
| "SafeCohort needs Python 3.11 or newer" | Install Python as in step 1, then start again |
| Windows shows "Windows protected your PC" | Press **More info**, then **Run anyway**. It appears for any downloaded `.bat` file |
| "The install failed" | Check your internet connection. It is only needed for the first start |
| "Load a dataset first", or the data is from an older version | Load the folder again on the page |
| "has no CSV files" | Pick the folder that holds the CSV files. A zip has to be unzipped first, or dropped on the page |
| "clinical.duckdb is in use" or "already open in another window" | Close the other SafeCohort window, or press Ctrl+C in it, and start again |
| "Refused" | Not a fault: that count could reveal someone. The page says why and what to try |

## One command, without the page

```
pip install -e .
python -m clinical PATH_TO_DATA
```

`PATH_TO_DATA` can be the zip, a folder, or one or more CSV files. A table may be split over
several files, or all tables may sit in one CSV. Files are recognised by their columns. A file that
could be either diagnoses or prescriptions is not guessed at: the run asks for a clearer name.

It prints each step with its rows and time, how each file was read, how many rows were repaired or
lost, what each rule did, the privacy risk, and the answer to the research question. If a step
fails, the message names it and nothing is saved. The result is `out/clinical.duckdb`.

The first run makes `clinical.key`, the secret behind the made-up IDs. Never share or commit it.
With the same key, the same patient always gets the same made-up ID.

```
python -m clinical.demo PATH_TO_DATA                # the answer with 14 bad rows, then attacks
python -m clinical.query                            # page and count API on localhost:8000
python -m clinical.query --uploads                  # the same, and the page can load a dataset
python -m clinical.query --api-only                 # only the API, with documentation to try it in
python scripts/verify_answer.py PATH_TO_DATA_FOLDER # second, independent answer
pip install -e ".[dev]" && python -m pytest         # all tests, including the bad inputs
```

The server only listens on your own computer, and uploaded files are deleted after each run.

## Where everything is

`clinical/pipeline/run.py` is the main file. It calls each part in this order:

| Step | File | What it does |
|---|---|---|
| Ingestion | `sources.py`, `lines.py`, `load.py` | Recognise the files, check them line by line, load them as text |
| Privacy | `privacy.py` | Made-up IDs, date shifts, and removing identifying text |
| Normalization | `rules.py`, `dates.py` | Shared rules: why a row is rejected, how dates are read |
| | `patients.py` | Patients |
| | `events.py`, `drugs.py` | Diagnoses and prescriptions, and generic drug names |
| | `labs.py`, `units.py` | Lab results, one unit per test |
| Checks | `recheck.py`, `report.py`, `risk.py` | Does the answer hold, what was lost, who could be singled out |
| Privacy | `privacy.py` | The last search for leaks. One match stops the run |
| Every step | `steps.py`, `store.py` | Print and time each step, and save the store only if all of them pass |

`clinical/query/` answers questions: `model.py` is the shape of a query, `engine.py` counts and
decides what is safe, `messages.py` explains every refusal, and `api.py` and `page.html` are the
API and the page.

## Good to know

**New drug names.** A name outside our checked list (`clinical/pipeline/ingredients.txt`) is
confirmed when its drug code belongs to a drug we know. Any other is listed after the run with its
code and row count, and never guessed. Someone who knows drugs can add it to `drug_names.csv`,
which every later run reads. An entry is refused if a drug code contradicts it, or if the
ingredient itself is unknown.

```
name,ingredient
glucofage xr,metformin
```

**Does the answer depend on our cleaning?** The research question is answered again under six other
reasonable cleaning choices, such as keeping only the lowest of conflicting results. The answer
then says "holds" or "sensitive", and never the other counts.
[PRIVACY.md](clinical/query/PRIVACY.md) defines both.

**When there is no count.** Every error has a fixed `error` code for programs and a `message` for
people. Most also say why, and what to try. The API documentation (`--api-only`) shows an example
of each.

| Status | `error` | Meaning |
|---|---|---|
| 403 | `count_refused` | Too few patients, or too close to earlier answers. The reply lists both and never says which |
| 404 | `unknown_term` | No such code, or a rare one. Suggests close matches from the public list |
| 409 | `no_data` | No dataset is loaded |
| 413 | `query_too_long` | Over 10,000 bytes |
| 422 | `invalid_query` | Lists each field to fix |
| 429 | `too_many_queries` | Over 60 a minute from one visitor, or 600 from all |

`/status` shows whether each part of a running server works.

**Test data.** Nothing from the dataset is in this repository. The demo makes its bad rows from the
dataset at run time. The tests use short hand-written rows with the dataset's codes and units.

**Code style.** `ruff check` and `ruff format --check` keep every Python line within 100
characters.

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

## Why it works this way

- **Dates.** 03/04/2020 is only read when something settles it: one number is above 12, or the
  other dates in the same file that can be told apart all use one order.
- **Ages** are whole years on the calendar dates as written, so someone is 18 from the birthday
  itself.
- **Units.** HbA1c in % is 0.09148 times mmol/mol plus 2.152, the published master equation. The
  file labels globulin g/L, but its values of 2.0 to 3.5 are normal in g/dL and would be a tenth of
  normal in g/L for every patient, so only the label is wrong. eGFR is defined per 1.73 m2, so
  mL/min means the same. A test with no fixed unit uses the one seen most often.
- **Believable ranges** are wide. They catch typing mistakes and wrong units, not unusual results.
- **Combined drugs.** "Glipizide / metformin" counts for each of its ingredients.
- **"First" in a query** picks the earliest event before age and value limits are applied, so the
  limits test that event. **"After"** means a later day, because times are not kept.
- **Bad lines.** A line is checked by itself, so one broken quote can't swallow the rows after it.
- **Saving.** Raw rows stay in memory. The store is written as a draft and replaces the old one
  only when every step has passed, so a failed run changes nothing.
- **Database errors** are reported without the database's own words, because those can quote
  patient data.

## Privacy

- Patient, name, address, birthplace, SSN, licence, passport, encounter and payer details each
  become a made-up ID from a keyed hash. The same original always gets the same made-up ID. Without
  the key, nobody can rebuild the link by hashing names or IDs they know.
- All of a patient's dates move back by the same secret number of days, from 1 to 365.
- Ages are worked out on the real dates before shifting, because a shift can move an event across a
  birthday. No birth date is stored, and ages of 90 or more are stored as 90. Every gap between a
  patient's dates stays exact, so the gaps can still suggest an age over 90. That is one reason the
  store stays private.
- Identifying text is removed from notes and descriptions. The finished store is then searched
  again, and one match stops the run with nothing written.
- Counts are limited as explained in [clinical/query/PRIVACY.md](clinical/query/PRIVACY.md).

Data source: Coherent Data Set, MITRE, CC BY 4.0. All patients are synthetic. The data isn't in
this repository.
