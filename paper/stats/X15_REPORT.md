# X15 report

## Functions

`analysis.py` implements Wilson and exact Clopper–Pearson intervals, exact zero-failure sample sizing, exact two-sided McNemar, paired t intervals, episode-cluster percentile bootstrap with explicit seed, one-sided non-inferiority at the registered 0.05 margin, Cohen's kappa with a normal interval, Holm–Bonferroni, Benjamini–Hochberg, CSV input, and JSON output.

## Acceptance evidence

The fixed-seed `run_synthetic.py` generates a CSV campaign and writes `synthetic_results.json` with confirmatory H1–H10 corrections and secondary S1–S9 corrections. It runs without network access. `57/60` Wilson is `[86.3%, 98.3%]`; `190/200` is `[91.0%, 97.3%]`; zero-failure sizing is `ceil(log(0.05)/log(0.99)) = 299`; exact McNemar `(10, 2)` is `0.03857421875`, displayed as `0.0386`. The hand-computed 10-item agreement table gives Cohen's kappa `0.6`. `./make.ps1 check` passes with 36 tests.

## Reference-number review

No plan reference number was wrong. The McNemar value is exact `0.03857421875`, so the plan's `0.0386` is correct after rounding to four decimal places. The zero-failure expression gives 299 after ceiling.

## Results-table format

The input is CSV or equivalent JSON, one row per episode-strategy outcome. Required columns are `episode_id`, `model`, `domain`, `configuration`, `strategy`, `fully_put_right`, `a_rep`, `a_ref`, `delta`, and `cluster`. Optional agreement columns are `judge_label` and `human_label`. Binary values use `0` or `1`, continuous outcomes use decimal numbers, and `cluster` identifies the episode. Model, domain, and configuration define the registered strata. Output JSON is written with sorted keys for X16.
