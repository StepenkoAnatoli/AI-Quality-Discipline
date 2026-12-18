# Measure skill activation and paired gains across three arms

Run `python tools/skill_pairs.py < observations.json` on development data. Keep sealed evaluation tasks separate. The adjacent test provides an array example. Group by id and model. Use a different id per repeated trial. Run control, single and combined in randomized order with the same time budget, inputs, hidden checks and model. Mark expected before the run. Record active from actual skill invocation and passed from independent checks, both booleans.

Compare code-discipline alone and with pr-hygiene on a patch and a read-only explanation. Include near-misses where skills would over-trigger. For research compare source-verification with and without writing-specificity. Inspect every lost task even if total gains are positive. Counts are descriptive. This does not modify paid or sealed workflows.

Run the focused test with `cd tools && python -m unittest test_skill_pairs`.
