# How the query API protects patients

1. Only counts come out. No endpoint returns a record or an ID.
2. A count under 10 is refused. The privacy risk scores say "under 10" too.
3. Every answered query is remembered. A new one is refused if adding and subtracting the answers,
   in any combination, could give the count of a group that holds only patients from small cells. A
   cell is a set of patients who got the same yes or no from every query, and it is small if it has
   1 to 9 patients. The total number of patients counts as an answer too. A query is also refused
   if earlier answers already fix its count, because that would show that some group is empty.
4. Rules 2 and 3 give the same words, so a refusal doesn't say which rule applied or how close the
   count was. The reply lists both possible reasons, why the rule exists and what to try, and
   repeats only the query itself.
5. A code that fewer than 10 patients have gets the same reply as one that doesn't exist. Only
   names that 10 or more patients have can be searched for.

The research question counts as answered from the start, so no other query can block it. Repeating
an answered query always works, even reworded. The history file holds queries only, never patients
or counts. It is tied to the data, so rebuilding from the same files keeps it and different files
start afresh.

The check is linear algebra: each query is a row of zeros and ones over the large cells. While
those rows are independent, no sum of them can cancel every large cell and leave only a small one.
Overlap alone is fine, so most harmless questions still get an answer. The sums are done modulo a
large prime, which can only cause an extra refusal, never a leak. An answered query is saved before
its count is returned, so a crash can't make the guard forget it.

**How combined queries could reveal someone.** "Diabetes" gives 382. "First recorded by age 49"
gives 370 and "from age 51" gives 11. Each looks safe, but 382 - 370 - 11 leaves one patient, first
recorded at 50. Repeating all three with a second diagnosis added would show whether that patient
has it. The guard refuses the query that would complete the set.

**Ages of 90 and over** are stored as 90, so a query can't set a finer limit up there.

**Loading a dataset from the page** only works on your own computer. The server refuses other host
names, and files are sent in a way that makes browsers block other websites from sending them.

## The "holds or sensitive" label

The research question comes with one word: whether its count depends on how we cleaned the data.
While building the store, the pipeline answers the question again under six other reasonable
choices: keep only the lowest, the highest or none of the conflicting results of one day, leave out
records dated after death, leave out results whose unit we corrected, and leave out drug names we
only know from the drug code.

- **holds**: under every choice, fewer than 10 patients (or 5% of the count, if that is more) would
  enter or leave it.
- **sensitive**: under at least one choice, that many or more would.

Only the word is kept. The other counts are never shown, logged or stored. The limit is never finer
than 10 patients, so the word can't point to a smaller group. That makes it coarse for small
counts.

**Why only this question.** We tested the label on other questions too. In 60 pairs of queries that
the guard allows, the word changed between them because of fewer than 10 patients. Someone choosing
queries freely could use that to learn about a small group. One fixed question, answered once,
can't be used so.

## Limits

- **Exact sums only.** The guard stops counts from being combined into a small group. It doesn't
  stop reasoning about likelihood, or people who already know other facts.
- **Refusals say a little.** A refusal means some group would be under 10, and that depends on real
  data.
- **Order matters.** An early query can block a later, reasonable one.
- **One shared history.** This stops people pooling answers, but one user can block another. There
  are no logins. Each visitor can send 60 queries a minute.
- **New data starts afresh.** Two versions of a dataset that differ by a few patients could be
  compared.
- **One process per store.** Two servers running together don't see each other's new answers.
  Deleting the history file resets the guard, and so does access to the store file, so both must
  stay private.
