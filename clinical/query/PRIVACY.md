# How the query API protects patients

1. Only counts come out. No endpoint returns a record or an ID.
2. A count under 10 is refused. The privacy risk scores say "under 10" too.
3. Every answered query is remembered, and splits the patients into those who match and those who don't. Together, the answered queries sort everyone into groups that no combination of answers can look inside. A new query is refused if it would leave any of these groups with 1 to 9 patients. It is also refused if a different query picks exactly the same patients, because that shows nobody fits one but not the other.
4. Rules 2 and 3 give the same words, so a refusal doesn't say which rule applied or how close the count was.
5. A code that fewer than 10 patients have gets the same reply as one that doesn't exist. Only names that 10 or more patients have can be searched for.

The research question counts as answered from the start, so no other query can block it. Repeating an answered query always works, even reworded. The history file holds queries only, never patients or counts. It is tied to the data, so rebuilding from the same files keeps it and different files start afresh.

**How combined queries could reveal someone.** "Diabetes" gives 382. "First recorded by age 49" gives 370 and "from age 51" gives 11. Each looks safe, but 382 - 370 - 11 leaves one patient, first recorded at 50. Repeating all three with a second diagnosis added would show whether that patient has it. The guard refuses the query that would complete the set.

## Limits

- **Refusals say a little.** A refusal means some group would be under 10, and that depends on real data.
- **Order matters.** An early query can block a later, reasonable one.
- **One shared history.** This stops people pooling answers, but one user can block another. There are no logins. A server takes 300 queries a minute in total.
- **New data starts afresh.** Two versions of a dataset that differ by a few patients could be compared.
- **One process per store.** Two servers running together don't see each other's new answers. Deleting the history file resets the guard, and so does access to the store file, so both must stay private.
