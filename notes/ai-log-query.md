# AI log: query API

- **Used for:** writing the query model, SQL, privacy guard and tests in `clinical/query/` and `tests/query/`.
- **Got wrong:** the first version matched drug names exactly, so a patient on a combination such as "glipizide / metformin" was missed.
- **Changed:** a drug query now matches any whole ingredient, with a test for it.
- **Rejected:** adding random noise to counts, because the brief asks for an exact answer.
