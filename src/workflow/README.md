# workflow: Vertex AI pipelines

Builds and submits the Retrain (Train → Predict → Score → Gate) and Eval (Predict → Score) pipelines. What they do, the gate and how to run them: main [README](../../README.md#ml-workflow-vertex-ai-pipelines).

## Setup and rebuilding

- **GCP (once):**
  - `triage-service-acc` needs Agent Platform User, Storage Admin, Service Account User, Artifact Registry Writer and Logs Writer.
  - Whoever submits needs Cloud Build Editor, Service Account User and Service Usage Consumer.
  - For the GitHub Action, `github-ci` needs Agent Platform User, Storage Object Admin on the bucket, and Service Account User on `triage-service-acc`.
  - Upload the two label files from `data/eval/` to `gs://ac215-triage-data/eval/`. Upload them again whenever the labels change (a new `data/eval.dvc`), because the pipeline scores against this copy.
- **Rebuild the image** after changing anything in `src/ingester/`, since the image holds a copy of the code. After committing (the tests run inside the build):
  ```bash
  gcloud builds submit src/ingester --config src/ingester/cloudbuild.yaml --substitutions _TAG=$(git rev-parse --short HEAD)
  ```
  Then update `INGESTER_IMAGE` in `src/workflow/docker-shell.sh`. On `main` that starts a retrain. Changes to `cli.py` don't need a rebuild.
- The compiled pipelines (`src/workflow/*.yaml`) contain the W&B key, so they are git-ignored.
