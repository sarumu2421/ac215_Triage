import gzip
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

from snapshot_trials import build_snapshot, load_snapshot, snapshot_exists, write_snapshot  # noqa: E402

# no network or db needed: fake trials + a fake CT.gov version response

VERSION = {"apiVersion": "2.0.5", "dataTimestamp": "2026-10-17T09:00:05"}


def fake_trial(nct_id, title="a trial"):
    return {"protocolSection": {"identificationModule": {"nctId": nct_id, "briefTitle": title}}}


TRIALS = [fake_trial("NCT00000003"), fake_trial("NCT00000001"), fake_trial("NCT00000002")]


def test_same_trials_any_order_give_identical_files():
    # DVC versions by content hash - the same data must give the same bytes, or every
    # re-run would look like a new version
    data1, manifest1 = build_snapshot(TRIALS, VERSION)
    data2, manifest2 = build_snapshot(list(reversed(TRIALS)), VERSION)
    assert data1 == data2
    assert manifest1 == manifest2


def test_different_data_gives_different_fingerprint():
    _, m1 = build_snapshot(TRIALS, VERSION)
    _, m2 = build_snapshot(TRIALS + [fake_trial("NCT00000004")], VERSION)
    assert m1["sha256"] != m2["sha256"]


def test_manifest_contents():
    data, manifest = build_snapshot(TRIALS, VERSION)
    assert manifest["snapshot_id"] == "ctgov-2026-10-17"  # named after CT.gov's data date
    assert manifest["data_timestamp"] == "2026-10-17T09:00:05"
    assert manifest["n_trials"] == 3
    assert manifest["query"]["condition"] == "breast cancer"
    # trials stored sorted by nct_id, one json per line
    lines = gzip.decompress(data).decode().splitlines()
    assert [json.loads(line)["protocolSection"]["identificationModule"]["nctId"] for line in lines] == [
        "NCT00000001", "NCT00000002", "NCT00000003",
    ]


def test_write_then_load_roundtrip(tmp_path):
    assert not snapshot_exists(tmp_path)
    data, manifest = build_snapshot(TRIALS, VERSION)
    write_snapshot(data, manifest, tmp_path)
    assert snapshot_exists(tmp_path)

    trials, loaded_manifest = load_snapshot(tmp_path)
    assert loaded_manifest == manifest
    assert [t["protocolSection"]["identificationModule"]["nctId"] for t in trials] == [
        "NCT00000001", "NCT00000002", "NCT00000003",
    ]


def test_tampered_snapshot_is_rejected(tmp_path):
    # a file that doesn't match its manifest must not load as if it were that version
    data, manifest = build_snapshot(TRIALS, VERSION)
    write_snapshot(data, manifest, tmp_path)
    edited = gzip.compress(gzip.decompress(data).replace(b"a trial", b"edited!"))
    (tmp_path / manifest["file"]).write_bytes(edited)
    with pytest.raises(ValueError, match="doesn't match its manifest"):
        load_snapshot(tmp_path)
