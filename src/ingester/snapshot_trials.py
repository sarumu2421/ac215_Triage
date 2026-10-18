# snapshot_trials.py - save one version of the trial data: every open breast cancer trial
# from CT.gov -> data/ctgov/trials.jsonl.gz + manifest.json. this folder is the dataset DVC
# tracks (like cheese_dataset/ in data-versioning tutorial): dvc add, dvc push,
# then a git tag (dataset_v1, ...) names the version. main.py then loads from this folder
# instead of calling CT.gov live, so the database always matches a known version
# run (from src/ingester): uv run python snapshot_trials.py
import gzip
import hashlib
import json
import os

from fetch_trials import BASE_URL, FIELDS, fetch_trials, fetch_version

CONDITION = "breast cancer"
STATUSES = ["RECRUITING", "NOT_YET_RECRUITING"]
# repo-root data/ctgov when run locally; set SNAPSHOT_DIR to wherever ./data is mounted in docker
SNAPSHOT_DIR = os.environ.get(
    "SNAPSHOT_DIR",
    os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "ctgov")),
)
DATA_FILE = "trials.jsonl.gz"
MANIFEST_FILE = "manifest.json"


def build_snapshot(trials, version):
    # returns (gzipped jsonl bytes, manifest dict). same trials -> byte-identical files, so
    # DVC sees "no change" instead of a fake new version: sort by nct_id (api order can vary),
    # sort json keys, gzip w a fixed timestamp. the manifest only holds facts about the data
    # (no "created at" time) for the same reason
    trials = sorted(trials, key=lambda t: t["protocolSection"]["identificationModule"]["nctId"])
    jsonl = "".join(json.dumps(t, sort_keys=True) + "\n" for t in trials).encode()
    manifest = {
        # one id per CT.gov data date (CT.gov refreshes its data once a day)
        "snapshot_id": f"ctgov-{version['dataTimestamp'][:10]}",
        "source": BASE_URL,
        "api_version": version["apiVersion"],
        "data_timestamp": version["dataTimestamp"],
        "query": {"condition": CONDITION, "statuses": STATUSES, "fields": FIELDS},
        "n_trials": len(trials),
        "file": DATA_FILE,
        # fingerprint of the trial data itself (uncompressed), checked again when loading
        "sha256": hashlib.sha256(jsonl).hexdigest(),
    }
    return gzip.compress(jsonl, mtime=0), manifest


def write_snapshot(data, manifest, snapshot_dir=SNAPSHOT_DIR):
    os.makedirs(snapshot_dir, exist_ok=True)
    with open(os.path.join(snapshot_dir, DATA_FILE), "wb") as f:
        f.write(data)
    with open(os.path.join(snapshot_dir, MANIFEST_FILE), "w") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")


def load_snapshot(snapshot_dir=SNAPSHOT_DIR):
    # read a saved snapshot -> (trials, manifest). checks the fingerprint, so a corrupted or
    # hand-edited file can't silently load as if it were that version
    with open(os.path.join(snapshot_dir, MANIFEST_FILE)) as f:
        manifest = json.load(f)
    with open(os.path.join(snapshot_dir, manifest["file"]), "rb") as f:
        jsonl = gzip.decompress(f.read())
    if hashlib.sha256(jsonl).hexdigest() != manifest["sha256"]:
        raise ValueError(f"{snapshot_dir} doesn't match its manifest (sha256) - re-pull it w dvc pull")
    trials = [json.loads(line) for line in jsonl.decode().splitlines()]
    return trials, manifest


def snapshot_exists(snapshot_dir=SNAPSHOT_DIR):
    return os.path.exists(os.path.join(snapshot_dir, MANIFEST_FILE))


if __name__ == "__main__":
    version = fetch_version()
    trials = fetch_trials(CONDITION, STATUSES)  # no max_results -> every matching trial
    data, manifest = build_snapshot(trials, version)
    write_snapshot(data, manifest)
    print(f"saved {manifest['snapshot_id']}: {manifest['n_trials']} trials "
          f"({len(data) / 1e6:.1f} MB) -> {SNAPSHOT_DIR}")
