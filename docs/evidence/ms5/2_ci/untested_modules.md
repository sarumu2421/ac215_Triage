# what lacks tests (ms5)

numbers from the latest ci run (the `coverage_*.png` screenshots below). every image runs its tests in
its docker build (`pytest --cov` / `vitest --coverage`) and the build fails under 85% (`min_cov` in
`.github/workflows/ci.yml`). ci runs on every push (all branches but `deploy`) and every pull request.

| service | coverage (statements) | min enforced |
|---|---|---|
| api | 92% (91.75%) | 85% |
| ingester | 89% (88.69%) | 85% |
| patients | 92% (91.53%) | 85% |
| frontend | 99.07% (lines), 91.97% branches | 85% |

ci on a pull request: `pr_checks.png` (pr #21 - every job runs twice, `(push)` = the branch alone,
`(pull_request)` = the branch merged w main, before merging. push/acceptance jobs skip: integrate only)

screenshots (coverage table from each build job's log): `coverage_api.png`, `coverage_ingester.png`,
`coverage_patients.png`, `coverage_frontend.png`

note: pytest-cov only measures files the tests import, so the % above is over the files in the tables below.
scripts no test imports aren't in the % at all - they're listed under "no tests".

## partly tested (in coverage, < 85%)

| file | coverage | notes |
|---|---|---|
| `src/ingester/classify_criteria.py` | 53% | keyword tagger, called by `load_db.py` at load time (qwen tags come after); some keyword rules not hit by tests |
| `src/ingester/split_criteria.py` | 71% | main split path tested; some text-format branches not |
| `src/ingester/fetch_trials.py` | 79% | api fetch tested w fakes; some branches not |
| `src/api/app.py` | 81% | routes tested via the api modules; some app setup lines not |

everything else in coverage is >= 86% (most 90-100%). the lowest frontend file is `src/frontend/src/api.js` at 89%: its uncovered lines
45-55 are `fetchTopCriteria`, which the ui doesn't call (match does retrieval itself).

## no tests (not imported by any test)

| file | what it is | why no unit test |
|---|---|---|
| `src/ingester/train/task.py` | lora fine-tune of qwen (vertex train step) | needs a gpu + ~2h; checked end to end by the retrain pipeline + its gate (see `../1_ml_pipeline/`) |
| `src/ingester/eval/predict_qwen.py` | runs the adapter on dev/test (predict step) | needs the model + gpu; same as above |
| `src/ingester/eval/score_qwen.py` | precision/recall/f1 per type (score step) | only run in the pipeline; its output format is covered by `test_gate.py` |
| `src/ingester/train/gemini_label.py`, `train/make_train_set.py` | build training labels w gemini (ms3, one-off) | one-off data scripts, output versioned w dvc |
| `src/ingester/eval/make_eval_set.py`, `bootstrap_ci.py`, `plot_f1_ci.py`, `plot_per_type.py` | eval set + ms3 charts/cis | one-off analysis scripts |
| `src/ingester/prompts/prompt_v2.py`, `prompt_v3.py` | old prompts (v4 is served) | kept for ms3 comparison only |
| `src/workflow/cli.py` | builds + submits the vertex pipelines | tested by running it (pipeline runs in `../1_ml_pipeline/`), no unit tests |
| `src/data-versioning/` | dvc container (no python code) | - |
| `src/ingester/stress_test.py`, `try_qwen.py`, `src/api/try_match.py` | manual dev scripts | left out of coverage on purpose (`omit` in pyproject.toml) |

## what would be next

- unit test `score_qwen.py` on a tiny fake predictions file (it decides what the gate sees)
- `cli.py`: test that `--retrain` / `--gate` build a pipeline w the right steps (compile only, no submit)
- `split_criteria.py` / `fetch_trials.py`: a few more real-world text + api error cases
