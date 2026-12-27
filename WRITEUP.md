# SafeCohort: design in one page

**Answer to the research question: 66 patients.** A second script that shares no code with the pipeline reads the raw files and also gets 66. The method also agrees on two halves of the data with different patients (32 and 34).

## Design

`python -m clinical FOLDER` loads four CSVs as plain text into DuckDB, cleans them with a fixed list of rules, and writes one de-identified store. A small API counts patients in that store and never returns a record.

- **Nothing disappears silently.** Every rejected row is logged with its file, row number and reason, but not its content. Every rule reports how many rows it touched.
- **Units are checked against medicine, not only labels.** 12,773 total protein results are labelled g/dL but hold g/L values (60 to 80), so we divide them by 10. The same number of globulin results are labelled g/L but hold g/dL values, so we fix the label.
- **Ages are computed before dates are shifted.** Moving a patient's dates can push an event across a birthday and change who counts as 18. We store the age at each event and no birth date.
- **Privacy fails closed.** The finished store is compared with every identifying value in the input. One match stops the run and nothing is written.

## Our own features

- **Overlapping-query guard.** Two safe counts can be subtracted to expose one person. We refuse a query when the patients it adds or drops, compared with any answered query, number 1 to 9. The idea came from the brief's written question about combined queries, and we chose to build it.
- **Risk score.** Birth date, sex and city single out 1,470 of 3,539 patients in the raw files. Sex and age single out 14 in our store. A full diagnosis history still singles out 3,411, which is why the store stays private and only counts come out.

## Limits

- The guard compares queries in pairs. Three or more could still be combined. A full fix needs a query audit or random noise, and noise would change exact answers.
- The leak check finds values from `patients.csv`. It can't spot a new name typed into a note.
- Only four tests have fixed unit rules, and only HbA1c has a believable range. Other tests use their most common unit.
- 2,146 numeric results share a patient, test and time with a different value. We keep them all, because we can't tell which is right.

## Left out, and why

- **Encounter and payer IDs, addresses and names:** no count needs them, so we drop them instead of storing replacements. One made-up patient ID stands in for them.
- **ECG images and waveforms:** they can't be counted and could identify someone.
- **Logins and rate limits:** needed for real use, but not to show the idea.
- **Plain-English questions:** a wrong translation would give a confident wrong count.

## AI log

We used Claude to compare the problem statements, plan, profile the data, and write the code, tests and documents.

| What it got wrong | What changed |
|---|---|
| Suggested ML record matching before reading the brief | Rejected: the files already join on patient ID |
| Matched drug names exactly, missing combination drugs | Matches any whole ingredient |
| Let DuckDB guess the CSV format, so one bad line stopped a small load | Columns are named outright |
| Left the death date out of the required columns | Found while building the demo, now checked at load |
| First risk score reported 0 patients at risk | Grouping was wrong, now fixed and tested |

We rejected plain hashing of IDs (anyone with the original IDs could redo it), ages taken from shifted dates, and random noise in counts.
