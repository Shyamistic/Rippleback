# Frozen statistics analysis

`analysis.py` is the frozen implementation used by X15 and X16. It accepts a CSV results table with one row per episode-strategy outcome. Required columns are `episode_id`, `model`, `domain`, `configuration`, `strategy`, `fully_put_right`, `a_rep`, `a_ref`, `delta`, `cluster`, and optional agreement columns `judge_label`, `human_label`. Binary values are `0` or `1`; continuous values are decimal numbers. `cluster` identifies the episode, and strata are represented by the combination of model, domain, and configuration. The equivalent JSON representation is an array of objects with the same keys.

The module provides Wilson and exact Clopper-Pearson intervals, zero-failure sizing, exact McNemar, paired intervals, episode-cluster bootstrap, non-inferiority at the registered margin `delta=0.05`, Cohen's kappa, Holm-Bonferroni, and Benjamini-Hochberg. Bootstrap seeds are required arguments. `run_synthetic.py` generates a fixed-seed campaign and writes `synthetic_results.json`; it demonstrates every confirmatory and secondary correction without network access.

The plan's reference values are checked by tests. Exact McNemar for discordances 10 and 2 is `0.03857421875`, reported as `0.0386` to four decimals. The zero-failure calculation is `ceil(log(0.05)/log(0.99)) = 299`.
