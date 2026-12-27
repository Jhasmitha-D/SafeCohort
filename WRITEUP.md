# SafeCohort: design in one page

**Answer: 66 patients.** A second script, sharing no code with the pipeline, also gets 66 from the raw files. Researchers wait for data teams just to learn if a study has enough patients. SafeCohort gives them that count without showing a record.

## Design

`python -m clinical DATA` reads a zip, a folder or any mix of CSVs, cleans them with fixed rules, and writes one de-identified store. An API and a page count patients in it.

- **Nothing disappears silently.** Clear mistakes are repaired and other bad rows rejected with a reason. Every rule reports its rows, and a warning appears if lost rows could change the answer.
- **Units are checked against medicine.** 12,773 total protein results say g/dL but hold g/L, so we divide by 10.
- **Made-up IDs** replace names, addresses and all ID numbers. Each patient's dates shift by one secret amount.
- **Privacy fails closed.** The finished store is searched for identifying text. One match stops the run.

## Our own feature: the combined-query guard

The brief asks how safe counts could be combined to expose someone. Ours could: 382 - 370 - 11 left one patient. So we built a guard that refuses any query whose answer could be added to or subtracted from earlier ones to describe fewer than 10 people.

## Limits

- A full diagnosis history singles out 3,411 of 3,539 patients, and date gaps can suggest an age over 90. So the store stays private.
- The guard refuses some harmless queries, and a refusal itself reveals a little.
- The leak check can't recognise a stranger's name in a note.

## Left out, and why

- **ECG images** can't be counted and could identify someone.
- **Logins** are needed for real use, not to show the idea.
- **Plain-English questions** could be mistranslated into a confident wrong count.

## AI log

We used Claude to plan, profile the data, and write and audit the code and documents.

| What it got wrong | What changed |
|---|---|
| One unclosed quote silently lost 15,876 rows | Lines are checked one by one |
| The guard compared queries only in pairs | It now checks every combination |
| Dropped names and IDs instead of replacing them | Now replaced, as the brief says |
| Hid date gaps after age 90 | Undone: the brief wants one equal shift |

We rejected plain hashing of IDs, ages taken from shifted dates, and random noise in counts.
