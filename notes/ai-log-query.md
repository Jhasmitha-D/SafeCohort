# AI log: query API

- **Used for:** writing the query model, SQL, privacy guard and tests in `clinical/query/` and `tests/query/`.
- **Got wrong:** the first version matched drug names exactly, so a patient on a combination such as "glipizide / metformin" was missed.
- **Changed:** a drug query now matches any whole ingredient, with a test for it.
- **Rejected:** adding random noise to counts, because the brief asks for an exact answer.
- **Got wrong:** the first guard compared queries in pairs. An audit isolated one patient with three queries, so it now tracks the groups all answers create together.
- **Got wrong:** an earlier query could block the research question. It now counts as answered from the start.
- **Got wrong:** the group-based guard then refused far too much, such as stroke with clopidogrel (459 patients). It now refuses only when the counts could really be combined into a small group.
