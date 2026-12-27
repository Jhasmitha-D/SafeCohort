# SafeCohort: design in one page

**Answer: 66 patients.** A second script that shares no code with the pipeline reads the raw files and also gets 66. Researchers often wait for a data team to clean and approve patient data before learning if a study has enough patients. SafeCohort gives them that count without showing them a record.

## Design

`python -m clinical DATA` reads a zip, a folder or any mix of split and combined CSVs, applies a fixed list of rules, and writes one de-identified store. An API and a page count patients in it.

- **Nothing disappears silently.** Lines are checked one by one, so a broken row can't damage its neighbours. Clear mistakes are repaired, the rest rejected with a reason, and every rule reports its rows. A warning appears if lost rows could change the answer.
- **Units are checked against medicine.** 12,773 total protein results say g/dL but hold g/L values, so we divide them by 10.
- **Made-up IDs** replace names, addresses and every ID number, using a keyed hash. Dates shift per patient. Ages are computed first, because a shift can cross a birthday.
- **Privacy fails closed.** Identifying text is removed, then the store is searched again. One match stops the run.

## Our own feature: the combined-query guard

The brief asks how safe counts could be combined to expose someone. With 382, 370 and 11 we could isolate one patient, so we built a guard. It tracks the groups that all answered queries create together, and refuses any query that would leave a group of 1 to 9. We also score how many patients known details single out: 1,470 of 3,539 in the raw files, 14 by sex and age in our store.

## Limits

- A full diagnosis history still singles out 3,411 patients, so the store stays private and only counts come out.
- The guard refuses some harmless queries, and a refusal itself reveals a little.
- The leak check knows the names in the patient file. It can't recognise a stranger's name in a note.
- 30 common tests have believable ranges. Others only need a known unit.
- After 364 record days past the 90th birthday, dates merge.

## Left out, and why

- **ECG images:** can't be counted, and could identify someone.
- **Logins:** needed for real use, not to show the idea.
- **Plain-English questions:** a wrong translation gives a confident wrong count. Names can be searched instead.

## AI log

We used Claude to plan, profile the data, and write and audit the code, tests and documents.

| What it got wrong | What changed |
|---|---|
| One unclosed quote silently lost 15,876 rows | Lines are now checked one by one |
| The first guard compared queries only in pairs | Three queries beat it, so it now tracks groups |
| Dropped names and IDs instead of replacing them | Now replaced, as the brief says |
| Matched drug names exactly, missing combinations | Matches any whole ingredient |

We rejected plain hashing (anyone with the IDs could redo it), ages from shifted dates, and random noise in counts.
