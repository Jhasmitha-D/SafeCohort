# AI log: pipeline and privacy

Used for: profiling the files, writing the pipeline, rules and tests.

What it got wrong, and the fix:
- Let DuckDB detect the CSV format. One bad line in a small file stopped the load, so columns are now named outright.
- A test for bad lines mixed two kinds of line ending and failed for the wrong reason. The test was fixed.

Changed or rejected:
- Rejected computing age from shifted dates, because a shift can cross a birthday.
- Rejected trusting unit labels. Total protein is labelled g/dL but mostly holds g/L values.
- Rejected plain hashing of patient IDs, because anyone with the original IDs could redo it.
- Left DEATHDATE out of the required columns. The demo data showed it, and loading now checks for it.
- The first risk score said 0 patients were at risk, because it grouped everyone together. Fixed, with a test.
- An audit found that one unclosed quote made DuckDB swallow 15,876 rows without a word. Lines are now checked one by one before loading.
- Names, addresses and other IDs were dropped at first. The brief says replace, so they now get made-up IDs.
- The first leak check missed a plain surname in a note, and a city called Normal would have stopped a good run. Both have tests now.
- Hid the gaps between dates after the 90th birthday. That broke the brief's rule of one equal shift, so it was undone and is stated as a limit.
- Two rows for one patient with different birth dates were logged as identical copies. Both are now rejected with a warning.
- Claude suggested the "holds or sensitive" check after comparing similar tools. The idea is sensitivity analysis, long used in research. It was planned for every query, but a test showed the label could expose a small group, so only the research question has it.
