# data-versioning: DVC

The container that versions the datasets in `data/`. How data versioning works and how to make a new version: main [README](../../README.md#data-versioning).

## Details

- Runs DVC for the datasets in `data/` (adapted from the course's data-versioning tutorial). `docker compose run --rm data-versioning` opens a shell; `docker compose run --rm data-versioning dvc <command>` runs one command (`dvc pull`, `dvc add`, `dvc push`, `dvc status -c`). Git commits and tags are made on your machine, outside the container.
- Profile `tools`: never starts with `docker compose up`, only with `docker compose run`.
- Mounts the whole repo at `/app` (DVC writes `.dvc` pointer files and needs `.git`), `../secrets → /secrets` (read-only) and `~/.config/gcloud` (read-only).
- Credentials: the service-account key from `GOOGLE_APPLICATION_CREDENTIALS` if set, otherwise your `gcloud auth application-default login`. The startup message says which one it uses. The service account has Storage Admin on the bucket.
- Unlike the tutorial, no `gcsfuse` / `--privileged`: the tutorial's images start in the bucket, ours are created locally, so DVC uploads them directly.
- Dependencies: `dvc`, `dvc-gs`.
