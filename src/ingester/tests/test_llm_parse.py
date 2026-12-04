import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from llm_parse import parse_output

# these only test parse_output (checking the model's reply) - no model or torch
# needed, so they run in the normal `uv run pytest`

GOOD = (
    '{"types": ["numeric"], "items": [{"concept": "LVEF", "negated": false, '
    '"threshold": ">= 60%", "time_window": null}]}'
)


def test_valid_json_is_parsed():
    data = parse_output(GOOD)
    assert data["types"] == ["numeric"]
    assert data["items"][0]["threshold"] == ">= 60%"


def test_json_wrapped_in_code_fence_or_extra_text():
    # small models often add ```json fences or a sentence before the json
    assert parse_output("```json\n" + GOOD + "\n```") is not None
    assert parse_output("Here is the result:\n" + GOOD) is not None


def test_empty_types_and_items_is_valid():
    assert parse_output('{"types": [], "items": []}') is not None


def test_not_json_is_invalid():
    assert parse_output("The patient must have LVEF of at least 60%.") is None
    assert parse_output('{"types": ["numeric"], "items": [}') is None  # broken json


def test_unknown_type_is_invalid():
    assert parse_output('{"types": ["biomarker"], "items": []}') is None


def test_item_missing_or_extra_key_is_invalid():
    missing = '{"types": [], "items": [{"concept": "LVEF", "negated": false, "threshold": null}]}'
    extra = (
        '{"types": [], "items": [{"concept": "LVEF", "negated": false, "threshold": null, '
        '"time_window": null, "unit": "%"}]}'
    )
    assert parse_output(missing) is None
    assert parse_output(extra) is None


def test_missing_types_or_items_is_invalid():
    assert parse_output('{"items": []}') is None
    assert parse_output('{"types": []}') is None


# criteria_to_parse tests - need a database (throwaway pgserver postgres, no docker)
# but no model and no internet: rows are inserted by hand

import pytest

pgserver = pytest.importorskip("pgserver")

import load_db
from llm_parse import PROMPT_VERSION, criteria_to_parse, save_result

MODEL = "test-model"


@pytest.fixture
def conn(tmp_path):
    from urllib.parse import parse_qs, urlparse

    srv = pgserver.get_server(str(tmp_path / "pgdata"), cleanup_mode="stop")
    u = urlparse(srv.get_uri())
    os.environ["DB_HOST"] = parse_qs(u.query)["host"][0]
    os.environ["DB_USER"] = "postgres"
    os.environ["DB_NAME"] = "postgres"
    os.environ["DB_PORT"] = "5432"

    with load_db.get_connection() as c:
        load_db.apply_schema(c)
        for nct in ("NCT00000001", "NCT00000002"):
            c.execute("insert into trials (nct_id) values (%s)", (nct,))
            for i, text in enumerate(["age > 18", "Known HIV infection"]):
                c.execute(
                    "insert into criteria (criterion_id, nct_id, section, position, text) "
                    "values (%s, %s, 'inclusion', %s, %s)",
                    (f"{nct}-inclusion-{i}", nct, i, text),
                )
        yield c


def ids(rows):
    return [r["criterion_id"] for r in rows]


def test_finds_all_unparsed_criteria(conn):
    assert len(criteria_to_parse(conn, MODEL)) == 4


def test_only_one_trial_when_nct_id_given(conn):
    assert ids(criteria_to_parse(conn, MODEL, "NCT00000002")) == [
        "NCT00000002-inclusion-0", "NCT00000002-inclusion-1",
    ]


def test_skips_already_parsed(conn):
    save_result(conn, "NCT00000001-inclusion-0", MODEL, "age > 18", "{}", {"types": [], "items": []})
    assert "NCT00000001-inclusion-0" not in ids(criteria_to_parse(conn, MODEL))
    assert len(criteria_to_parse(conn, MODEL)) == 3


def test_reparses_when_text_changed(conn):
    # parsed back when the criterion had different text -> stale, parse again
    save_result(conn, "NCT00000001-inclusion-0", MODEL, "age >= 21", "{}", {"types": [], "items": []})
    assert "NCT00000001-inclusion-0" in ids(criteria_to_parse(conn, MODEL))


def test_other_model_or_prompt_not_counted_as_done(conn):
    # results from a different model, or an older prompt version, don't count -
    # each (model, prompt version) gets its own rows
    save_result(conn, "NCT00000001-inclusion-0", "other-model", "age > 18", "{}", {"types": [], "items": []})
    conn.execute(
        "insert into llm_criteria (criterion_id, model, prompt_version, text) values (%s, %s, %s, %s)",
        ("NCT00000001-inclusion-1", MODEL, "old-version", "Known HIV infection"),
    )
    assert PROMPT_VERSION != "old-version"
    assert len(criteria_to_parse(conn, MODEL)) == 4


def test_invalid_json_result_saved_and_not_reparsed(conn):
    # a reply that failed parse_output is still saved (valid_json false) so it's
    # counted in the metric, and not re-run every time
    save_result(conn, "NCT00000001-inclusion-1", MODEL, "Known HIV infection", "garbage", None)
    row = conn.execute(
        "select valid_json, types, items from llm_criteria where criterion_id = 'NCT00000001-inclusion-1'"
    ).fetchone()
    assert row["valid_json"] is False and row["types"] is None and row["items"] is None
    assert "NCT00000001-inclusion-1" not in ids(criteria_to_parse(conn, MODEL))


def test_prompt_version_kept_separate(conn):
    # fine-tuned run saves under v4 (--prompt prompts/prompt_v4.py) - counts as done for v4
    # only, so the v2 rows the api serves now stay untouched until we switch it over
    save_result(conn, "NCT00000001-inclusion-0", MODEL, "age > 18", "{}", {"types": [], "items": []}, "v4")
    assert "NCT00000001-inclusion-0" not in ids(criteria_to_parse(conn, MODEL, version="v4"))
    assert "NCT00000001-inclusion-0" in ids(criteria_to_parse(conn, MODEL))  # default v2 still todo
    row = conn.execute("select prompt_version from llm_criteria").fetchone()
    assert row["prompt_version"] == "v4"


def test_adapter_must_match_prompt(tmp_path):
    # an adapter only works w the prompt it was trained on -> stop instead of saving bad rows
    from llm_parse import adapter_n_train

    (tmp_path / "train_config.json").write_text('{"prompt_version": "v4", "n_train": 1500}')
    assert adapter_n_train(str(tmp_path), "v4") == 1500
    with pytest.raises(SystemExit):
        adapter_n_train(str(tmp_path), "v2")


def test_chunks_splits_into_batches():
    # --batch-size: criteria go to the model in groups, last group can be smaller
    from llm_parse import chunks

    assert list(chunks([1, 2, 3, 4, 5], 2)) == [[1, 2], [3, 4], [5]]
    assert list(chunks([1, 2, 3], 1)) == [[1], [2], [3]]  # batch size 1 = old one-at-a-time
    assert list(chunks([], 4)) == []


def test_parse_batch_keeps_order(monkeypatch):
    # fake try_qwen (no torch/model needed): ask_batch answers each prompt in order.
    # checks every criterion gets its own reply back, + invalid replies stay invalid
    import types

    from llm_parse import parse_batch

    def fake_ask_batch(tok, model, device, prompts, system=None, max_new_tokens=200):
        return [GOOD if "age" in p else "not json" for p in prompts]

    monkeypatch.setitem(sys.modules, "try_qwen", types.SimpleNamespace(ask_batch=fake_ask_batch))
    results = parse_batch(None, None, "cpu", ["age > 18", "pregnant", "age < 75"])
    assert [raw for raw, _ in results] == [GOOD, "not json", GOOD]
    assert [data is not None for _, data in results] == [True, False, True]


def test_by_length_puts_short_criteria_first():
    # batching: similar-length criteria end up in the same batch
    from llm_parse import by_length

    todo = [{"criterion_id": "a", "text": "a long criterion text"},
            {"criterion_id": "b", "text": "short"},
            {"criterion_id": "c", "text": "medium text"}]
    assert [c["criterion_id"] for c in by_length(todo)] == ["b", "c", "a"]


# main() = the whole `python llm_parse.py ...` run, w a fake qwen (no torch, no model download)
# against the throwaway db above. checks what gets saved, not how the model is called

def fake_qwen(monkeypatch):
    # stands in for try_qwen: same names llm_parse imports, canned replies
    # ("age" criteria -> valid json, anything else -> not json)
    import types

    def ask(tok, model, device, prompt, system=None, max_new_tokens=200):
        return GOOD if "age" in prompt else "not json"

    def ask_batch(tok, model, device, prompts, system=None, max_new_tokens=200):
        return [ask(tok, model, device, p) for p in prompts]

    fake = types.SimpleNamespace(MODEL_NAME="fake-qwen", load_model=lambda: (None, None, "cpu"),
                                 ask=ask, ask_batch=ask_batch)
    monkeypatch.setitem(sys.modules, "try_qwen", fake)


def saved(conn):
    return conn.execute("select criterion_id, model, prompt_version, valid_json from llm_criteria "
                        "order by criterion_id").fetchall()


def test_main_tags_every_criterion(conn, monkeypatch, capsys):
    from llm_parse import main

    fake_qwen(monkeypatch)
    conn.commit()  # main opens its own connection -> it only sees committed rows
    main(["--batch-size", "2"])
    rows = saved(conn)
    assert len(rows) == 4  # every criterion, batched 2 at a time
    assert {(r["model"], r["prompt_version"]) for r in rows} == {("fake-qwen", PROMPT_VERSION)}
    assert sum(r["valid_json"] for r in rows) == 2  # the 2 "age > 18" criteria
    assert "parsed 4, valid json 2/4, batch size 2" in capsys.readouterr().out


def test_main_second_run_has_nothing_to_do(conn, monkeypatch, capsys):
    # everything already tagged -> stops before loading the model (= safe to rerun the cloud job)
    from llm_parse import main

    fake_qwen(monkeypatch)
    conn.commit()
    main([])
    with pytest.raises(SystemExit) as stop:
        main([])
    assert stop.value.code == 0
    assert "nothing to parse" in capsys.readouterr().out


def test_main_one_trial_and_limit(conn, monkeypatch):
    from llm_parse import main

    fake_qwen(monkeypatch)
    conn.commit()
    main(["NCT00000002", "--limit", "1"])
    assert [r["criterion_id"] for r in saved(conn)] == ["NCT00000002-inclusion-0"]


def test_main_prompt_file_sets_version(conn, monkeypatch):
    # --prompt prompts/prompt_v4.py -> rows saved under that file's version (v4), like the cloud run
    from llm_parse import main

    fake_qwen(monkeypatch)
    conn.commit()
    prompt = os.path.join(os.path.dirname(__file__), "..", "prompts", "prompt_v4.py")
    main(["--prompt", prompt, "--limit", "1"])
    assert saved(conn)[0]["prompt_version"] == "v4"


def test_main_stops_on_wrong_adapter_prompt(tmp_path, monkeypatch):
    # adapter trained w v4, run w the default v2 prompt -> exit before touching the db
    from llm_parse import main

    fake_qwen(monkeypatch)
    (tmp_path / "train_config.json").write_text('{"prompt_version": "v4", "n_train": 1500}')
    with pytest.raises(SystemExit):
        main(["--adapter", str(tmp_path)])


def test_parse_criterion_one_at_a_time(monkeypatch):
    from llm_parse import parse_criterion

    fake_qwen(monkeypatch)
    raw, data = parse_criterion(None, None, "cpu", "age > 18")
    assert raw == GOOD and data["types"] == ["numeric"]
    assert parse_criterion(None, None, "cpu", "pregnant")[1] is None
