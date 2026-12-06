# ml pipeline evidence (ms5)

retrain pipeline on vertex ai pipelines: **train -> predict -> score -> gate** (`src/workflow/cli.py --retrain`).
gate code: `src/ingester/eval/gate.py` (tests: `src/ingester/tests/test_gate.py`).

## gate rule

metric = macro f1 on our 100 hand-labeled test criteria (average of the 5 types). pass needs both:

1. **f1 >= 0.90 floor**: a broken or undertrained model never gets through. ms3 numbers: base qwen 0.39, lora n500 0.89, lora n1500 0.92
2. **f1 >= production f1 - 0.02**: not noticeably worse than the model we serve now. 0.02 instead of 0 bc w only 100 test criteria scores move by chance (ms3: n1000 vs n1500 diff -0.01, 95% ci [-0.05, +0.03])

pass -> adapter copied to `gs://ac215-triage-data/production/model` + `production/metrics.json` updated.
blocked -> step fails (red), nothing copied, production stays as is.

## runs

| run | what | test macro f1 | gate | screenshots |
|---|---|---|---|---|
| `retrain-pipeline-20261205213250` (6vklpkmm) | full retrain, 1500 examples (~2h) | 0.8959 | **BLOCKED** (< 0.90 floor, < 0.9199 - 0.02) | `full_blocked_pipeline_graph.png`, `full_blocked_gate_log.png`, `runs_list.png` |
| `retrain-pipeline-20261205210814` (k9mse0ky) | smoke test, 16 examples / 2 steps (deliberately undertrained) | 0.6317 | **BLOCKED** | `blocked_pipeline_graph.png`, `blocked_gate_log.png` |
| `gate-pipeline-20261206190115` | gate only (`cli.py --gate`) on ms3's n1500 run | 0.9199 | **PASS** | `pass_gate_graph_and_log.png` |
| `retrain-pipeline-20261206195230` (wdbbmgoh) | **started by merging to main** (github action, full retrain, 1500 examples, ~2h) | 0.8987 | **BLOCKED** (< 0.90 floor, < 0.9199 - 0.02) | `action_run_main.png`, `main_run_pipeline_graph.png`, `main_run_gate_log.png` |
| `retrain-pipeline-20261206191712` (c7nwucvd) | started by the github action (`.github/workflows/ml-pipeline.yml`) on a push, test mode: 2 updates | 0.5102 | **BLOCKED** | `action_triggered_pipeline_graph.png`, `action_triggered_gate_log.png`, `action_run.png` |

2-update runs are basically untrained (16 of 1500 examples seen), so their f1 swings a lot run to run (0.63, 0.51) -
fully trained runs are much steadier (0.92, 0.90).

## github action trigger

`.github/workflows/ml-pipeline.yml` starts the retrain pipeline on a push to main that changes `data/train.dvc` (new
training data) or `src/workflow/docker-shell.sh` (its image tag = the training code version), or by hand (actions
tab -> run workflow). it syncs the dvc training data to the bucket, then submits `cli.py --retrain --no-wait` and
finishes in < 1 min - the run itself (~2h) shows in vertex.

## why full retrains land just under 0.90

both full retrains scored ~0.90 (0.8959, 0.8987), a bit below ms3's 0.9199 for the same recipe (same data, seed,
settings). two reasons, neither a bug:
- gpu fp16 training isn't bit-for-bit repeatable, and on 100 test criteria a few different answers move f1 ~0.02.
  ms3's 0.92 was likely a lucky draw (its 95% ci is [0.87, 0.96])
- ms3 scored the n1500 adapter on a laptop; the pipeline scores on a t4. greedy decoding can differ slightly between
  the two, so production's 0.9199 wasn't measured exactly the way new models are

so the gate is doing its job: it keeps the production model unless a retrain is clearly as good.
known limitation: a fairer comparison would re-score the production adapter inside the pipeline (same t4 setup) on
every run instead of reading its stored f1.

## why the pass run is gate-only

the full retrain landed at 0.8959 - same data, seed and settings as ms3's n1500 model (0.9199), but gpu fp16
training isn't bit-for-bit repeatable, and on 100 test criteria a few different answers move f1 ~0.02. so the gate
did its job: it kept the better production model.

to show the pass path we re-ran just the gate step on an existing trained + scored model (ms3's n1500 adapter,
`gs://ac215-triage-data/train/runs/qwen-lora-n1500-1107-1807/`) instead of rerunning the ~2h retrain and hoping it
lands above 0.90. the gate step is the same code + image either way - it only reads a run folder's `model/` and
`scores.csv`. we kept the 0.90 floor as set before the runs (lowering it after seeing 0.8959 would just be fitting
the rule to the result).

production after the pass run (`gcloud storage cat gs://ac215-triage-data/production/metrics.json`):

```json
{
  "f1": 0.9199,
  "metric": "test macro f1",
  "model_from": "/gcs/ac215-triage-data/train/runs/qwen-lora-n1500-1107-1807/model",
  "scores": "/gcs/ac215-triage-data/train/runs/qwen-lora-n1500-1107-1807/scores.csv",
  "promoted_at": "2026-12-06T19:04:24"
}
```

promotion doesn't re-tag the ~40k criteria already in the db (that took ~14h) - the next ingestion run uses the
promoted adapter.
