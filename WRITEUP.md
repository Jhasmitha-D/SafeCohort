# SafeCohort: design in one page

**Answer: 66 patients.** A second script, sharing no code with the pipeline, also gets 66 from the raw files. Researchers wait for data teams just to learn if a study has enough patients. SafeCohort gives them that count without showing a record.

## Design

`python -m clinical DATA` reads a zip, a folder or any mix of CSVs, cleans them with fixed rules, and writes one de-identified store. An API and a page count patients in it.

- **Nothing disappears silently.** Clear mistakes are repaired and other bad rows rejected with a reason. Every rule reports its rows, and a warning appears if lost rows could change the answer.
- **Units are checked against medicine.** 12,773 total protein results say g/dL but hold g/L, so we divide by 10.
- **Made-up IDs** replace names, addresses and all ID numbers. Each patient's dates shift by one secret amount.
- **Privacy fails closed.** The finished store is searched for identifying text. One match stops the run.

## Our own features

**Combined-query guard.** The brief asks how safe counts could be combined to expose someone. Ours could: 382 - 370 - 11 left one patient. So we built a guard that refuses any query whose answer could be added to or subtracted from earlier ones to describe fewer than 10 people.

**"Holds or sensitive".** Cleaning involves judgement, so we answer the question again under six other reasonable choices, such as dropping conflicting results. The answer **holds**: none adds or removes 10 or more patients. Only that word is shown, and only for this question, because comparing labels across questions could expose a small group. Claude suggested it, borrowing the idea of sensitivity analysis from research, and we chose it.

## Limits

- A full diagnosis history singles out 3,411 of 3,539 patients, and date gaps can suggest an age over 90. So the store stays private.
- The guard refuses some harmless queries, and a refusal itself reveals a little.
- The leak check can't recognise a stranger's name in a note.

## Left out, and why

- **ECG images** can't be counted and could identify someone.
- **Logins** are needed for real use, not to show the idea.
- **Plain-English questions** could be mistranslated into a confident wrong count.

## AI log

Claude wrote the code, tests and documents, and audited them. We set the direction and made the decisions.

| What it got wrong | What changed |
|---|---|
| One unclosed quote silently lost 15,876 rows | Lines are checked one by one |
| The guard compared queries only in pairs | It now checks every combination |
| Dropped names and IDs instead of replacing them | Now replaced, as the brief says |
| Hid date gaps after age 90 | Undone: the brief wants one equal shift |

We rejected plain hashing of IDs, ages taken from shifted dates, and random noise in counts.
