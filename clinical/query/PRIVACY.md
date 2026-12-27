# How the query API protects patients

1. Only counts come out. No endpoint returns a record or an ID.
2. A count under 10 is refused, zero included.
3. Every answered query is remembered. A new query is refused if the patients in one group but not the other number 1 to 9, in either direction. It is also refused if a different query picks exactly the same patients, because that shows nobody fits one but not the other.
4. Rules 2 and 3 give the same words, so a refusal doesn't say which rule applied or how close the count was.

Repeating an answered query always works, even with its criteria renamed or reordered. The history file holds queries only, never patients or counts, and is replayed at start-up.

**Example.** "Diabetes" gives 50. "Diabetes, aged 89 or under" would give 49, so subtracting reveals that one patient is 90 or over. The second query is refused.

## Limits

- **Pairs only.** Three or more queries that are safe in pairs can still be combined to isolate someone. Stopping that needs a full query audit, or random noise with a fixed privacy budget (differential privacy). Noise would change the exact answer the brief asks for, so it was left out.
- **Refusals say a little.** A refusal means some group is under 10, and whether a query is refused depends on real data.
- **Order matters.** An early query can block a later, reasonable one. Ask the important question first.
- **One shared history.** This stops people pooling answers, but one user can block another. There are no logins or rate limits.
- **One process per store.** Two servers running together don't see each other's new answers. Deleting the history file resets the guard, and so does access to the store file, so both must stay private.
- **Restart after a pipeline run.** Counts released from older data are not compared with the new data.
