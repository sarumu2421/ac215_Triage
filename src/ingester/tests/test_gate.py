import csv
import json
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "eval"))

import gate

COLS = ["scored_at", "predictions", "split", "n", "type", "tp", "fp", "fn", "precision", "recall", "f1"]


def write_scores(path, test_f1, dev_f1=0.5):
    # a scores.csv like score_qwen.py writes: per-type rows + a macro row per split
    rows = [
        {"split": "dev", "type": "negation", "f1": "0.1"},
        {"split": "dev", "type": "macro", "f1": str(dev_f1)},
        {"split": "test", "type": "negation", "f1": "0.2"},
        {"split": "test", "type": "macro", "f1": str(test_f1)},
    ]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in COLS})


def make_run(tmp_path, test_f1):
    # a run folder: scores.csv + model/ w a fake adapter file
    run = tmp_path / "run"
    (run / "model").mkdir(parents=True)
    (run / "model" / "adapter_model.safetensors").write_text("new adapter")
    write_scores(run / "scores.csv", test_f1)
    return run


def set_production(tmp_path, f1):
    prod = tmp_path / "production"
    (prod / "model").mkdir(parents=True)
    (prod / "model" / "adapter_model.safetensors").write_text("old adapter")
    (prod / "metrics.json").write_text(json.dumps({"f1": f1}))
    return prod


# ---------- read_f1 ----------

def test_read_f1_takes_test_macro(tmp_path):
    write_scores(tmp_path / "s.csv", test_f1=0.63, dev_f1=0.60)
    assert gate.read_f1(tmp_path / "s.csv") == 0.63
    assert gate.read_f1(tmp_path / "s.csv", split="dev") == 0.60


def test_read_f1_takes_last_row_when_appended(tmp_path):
    path = tmp_path / "s.csv"
    write_scores(path, test_f1=0.5)
    with open(path, "a", newline="") as f:  # a later run appended to the same file
        csv.DictWriter(f, fieldnames=COLS).writerow({"split": "test", "type": "macro", "f1": "0.95"})
    assert gate.read_f1(path) == 0.95


def test_read_f1_no_macro_row_exits(tmp_path):
    path = tmp_path / "s.csv"
    with open(path, "w", newline="") as f:
        csv.DictWriter(f, fieldnames=COLS).writeheader()
    with pytest.raises(SystemExit):
        gate.read_f1(path)


# ---------- decide: the rule ----------

def test_decide_pass():
    assert gate.decide(0.93, 0.92) == (True, [])


def test_decide_below_floor():
    passed, reasons = gate.decide(0.63, 0.92)
    assert not passed
    assert any("floor" in r for r in reasons)


def test_decide_within_tolerance_passes():
    # 0.91 is lower than production 0.92, but within 0.02 (noise) and above the floor
    assert gate.decide(0.91, 0.92)[0]


def test_decide_worse_than_production_blocked():
    # above the floor, but more than 0.02 below a (hypothetical) better production model
    passed, reasons = gate.decide(0.92, 0.95)
    assert not passed
    assert any("production" in r for r in reasons)


def test_decide_no_production_only_floor():
    assert gate.decide(0.90, None)[0]
    assert not gate.decide(0.89, None)[0]


# ---------- main: pass copies, blocked doesn't ----------

def test_main_pass_promotes(tmp_path, capsys):
    run = make_run(tmp_path, test_f1=0.93)
    prod = set_production(tmp_path, f1=0.9199)
    code = gate.main(["--scores", str(run / "scores.csv"), "--model", str(run / "model"), "--production", str(prod)])
    assert code == 0
    assert "GATE: PASS" in capsys.readouterr().out
    assert (prod / "model" / "adapter_model.safetensors").read_text() == "new adapter"
    assert json.loads((prod / "metrics.json").read_text())["f1"] == 0.93


def test_main_blocked_copies_nothing(tmp_path, capsys):
    run = make_run(tmp_path, test_f1=0.63)
    prod = set_production(tmp_path, f1=0.9199)
    code = gate.main(["--scores", str(run / "scores.csv"), "--model", str(run / "model"), "--production", str(prod)])
    assert code == 1
    assert "GATE: BLOCKED" in capsys.readouterr().out
    assert (prod / "model" / "adapter_model.safetensors").read_text() == "old adapter"
    assert json.loads((prod / "metrics.json").read_text())["f1"] == 0.9199


def test_main_dry_run_copies_nothing(tmp_path, capsys):
    run = make_run(tmp_path, test_f1=0.95)
    prod = set_production(tmp_path, f1=0.9199)
    args = ["--scores", str(run / "scores.csv"), "--model", str(run / "model"), "--production", str(prod)]
    assert gate.main(args + ["--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert (prod / "model" / "adapter_model.safetensors").read_text() == "old adapter"


def test_main_pass_works_when_metadata_copy_fails(tmp_path, monkeypatch):
    # the /gcs mount refuses permission/timestamp copies (shutil.copystat) - promote must not need them
    def refuse(*args, **kwargs):
        raise OSError("operation not permitted")
    monkeypatch.setattr(shutil, "copystat", refuse)
    run = make_run(tmp_path, test_f1=0.93)
    prod = set_production(tmp_path, f1=0.9199)
    code = gate.main(["--scores", str(run / "scores.csv"), "--model", str(run / "model"), "--production", str(prod)])
    assert code == 0
    assert (prod / "model" / "adapter_model.safetensors").read_text() == "new adapter"


def test_main_first_promotion_creates_production(tmp_path):
    run = make_run(tmp_path, test_f1=0.92)
    prod = tmp_path / "production"  # doesn't exist yet
    prod.mkdir()
    code = gate.main(["--scores", str(run / "scores.csv"), "--model", str(run / "model"), "--production", str(prod)])
    assert code == 0
    assert (prod / "model" / "adapter_model.safetensors").exists()
