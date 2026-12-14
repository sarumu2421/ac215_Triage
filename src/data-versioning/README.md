# data-versioning: DVC

The container that versions the datasets in `data/`. How data versioning works and how to make a new version: main [README](../../README.md#data-versioning).

## Details

- Runs DVC for the datasets in `data/` (adapted from the course's data-versioning tutorial). `docker compose run --rm data-versioning` opens a shell; `docker compose run --rm data-versioning dvc <command>` runs one command (`dvc pull`, `dvc add`, `dvc push`, `dvc status -c`). Git commits and tags are made on your machine, outside the container.
- Profile `tools`: never starts with `docker compose up`, only with `docker compose run`.
- Mounts the whole repo at `/app` (DVC writes `.dvc` pointer files and needs `.git`), `../secrets → /secrets` (read-only) and `~/.config/gcloud` (read-only).
- Credentials: the service-account key from `GOOGLE_APPLICATION_CREDENTIALS` if set, otherwise your `gcloud auth application-default login`. The startup message says which one it uses. The service account has Storage Admin on the bucket.
- Unlike the tutorial, no `gcsfuse` / `--privileged`: the tutorial's images start in the bucket, ours are created locally, so DVC uploads them directly.
- Dependencies: `dvc`, `dvc-gs`.

## What is versioned

| Dataset | Path (DVC pointer in git) | Made by | Contents |
|---|---|---|---|
| Trial snapshot | `data/ctgov/` (`data/ctgov.dvc`) | `src/ingester/snapshot_trials.py` | `trials.jsonl.gz` (every open breast cancer trial, full CT.gov JSON) + `manifest.json` (snapshot ID, CT.gov's data date, query, trial count, sha256) |
| Synthetic patients | `data/patients/` (`data/patients.dvc`) | LLM (prompt in `src/patients/chatgpt_patients_prompt.md`) | `chatgpt_patients.json`, 100 patients |
| Training set | `data/train/` (`data/train.dvc`) | `src/ingester/train/make_train_set.py` (rows) + `train/gemini_label.py` (labels) | `criteria.csv` (1,500 criteria, 1 per trial, seed 3150, no eval trials) + `labels_v4.csv` (Gemini `gemini-3.8-flash` labels with prompt v4). Version `train_v1` |
| Eval set | `data/eval/` (`data/eval.dvc`) | Hand-labeled by the team (test rows drawn by `src/ingester/eval/make_eval_set.py --add`) | `criterion_labels.csv` = dev, 50 criteria; `criterion_labels_batch2.csv` = test, 100 new criteria (1 per trial, no overlap w dev). Each labeled for 5 types, plus each labeler's notes. Version `eval_v2.1` (label fixes to match the v4 rules) |

Current version: **`dataset_v1`** = trial snapshot `ctgov-2026-10-16` (3,264 trials, CT.gov data as of 2026-10-16).

## Which data version each container uses

| Container | Reads | Writes | How the version is recorded |
|---|---|---|---|
| `ingester` | `data/ctgov/` snapshot (mounted at `/versioned-data`) | `trials`, `criteria`, `snapshots` tables | Each `trials` row has `snapshot_id`; the `snapshots` table holds that snapshot's manifest. `snapshot_id` null = loaded live from CT.gov before a snapshot existed |
| `llm-parser` | `criteria` | `llm_criteria` | Each row has `model` + `prompt_version`, and the exact `text` it parsed |
| `embedder` | `criteria` (inclusion only) | `criterion_embeddings` | Each row has `model` (`gemini-embedding-2`) and the exact `text` it embedded |
| `embedder` | `trials` (title, conditions, brief summary) | `trial_embeddings` | One profile per trial with inclusion criteria; re-embedded when the text changes |
| `patients` | `data/patients/chatgpt_patients.json` (mounted at `/versioned-data`, `PATIENTS_FILE`) | `patients` table | The DVC version of `data/patients.dvc` in the checked-out commit |
| `api` | all tables above | — | Serves `LLM_MODEL` / `LLM_PROMPT_VERSION` results; matching uses `MATCH_MODEL` |
| `data-versioning` | `data/` | GCS bucket, `data/*.dvc` | — (it is the versioning tool) |

The derived tables (`criteria`, `llm_criteria`, `criterion_embeddings`) are not versioned separately: they are recomputed from a dataset version + the code, and each row records the model (and prompt version) that made it.

## Get the data (after cloning or pulling)

```bash
docker compose run --rm data-versioning dvc pull
```

Logs in with the service-account key from `.env` (or, if there is no key, your own `gcloud auth application-default login`). If the trial snapshot isn't there, `main.py` falls back to fetching live from CT.gov and leaves `snapshot_id` null, so the pipeline still runs.

## Make a new version

```bash
# 1. pull a fresh trial snapshot from CT.gov -> data/ctgov/ (or edit the patients file)
docker compose run --rm --no-deps ingester python snapshot_trials.py

# 2. track it + upload it to the bucket (inside the data-versioning container)
docker compose run --rm data-versioning dvc add data/ctgov
docker compose run --rm data-versioning dvc push

# 3. commit the pointer file and name the version (on your machine, like the tutorial)
git add data/ctgov.dvc
git commit -m "dvc: version ctgov snapshot <snapshot_id>"
git tag -a dataset_v2 -m "<what changed>"
git push --atomic origin <branch> dataset_v2

# 4. load it
docker compose run --rm -e MAX_TRIALS=all ingester
```

The same snapshot always produces byte-identical files (trials sorted, fixed gzip timestamp), so re-running step 1 on the same CT.gov data doesn't create a fake new version.

## Go back to a version

```bash
git checkout dataset_v1 -- data/ctgov.dvc     # the pointer file(s) as of that tag (dataset_v1 predates data/patients.dvc)
docker compose run --rm data-versioning dvc pull
```

`main.py` checks the snapshot's sha256 against its manifest before loading, so a corrupted or edited file is rejected.
