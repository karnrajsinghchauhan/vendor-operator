import json

import pytest

from vendor_operator.journal import JournalError, input_manifest, load, seal_run
from vendor_operator.ledger import GENESIS


def _inputs(tmp_path):
    d = tmp_path / "export"
    d.mkdir()
    (d / "sales.csv").write_text("a,b\n1,2\n")
    (d / "inventory.csv").write_text("x\n9\n")
    (d / "notes.txt").write_text("ignored")
    return d


def test_manifest_hashes_every_csv_sorted_and_ignores_other_files(tmp_path):
    d = _inputs(tmp_path)
    m = input_manifest(d)
    assert [f["name"] for f in m] == ["inventory.csv", "sales.csv"]
    assert all(len(f["sha256"]) == 64 and f["bytes"] > 0 for f in m)


def test_manifest_includes_extra_files_and_changes_when_data_changes(tmp_path):
    d = _inputs(tmp_path)
    extra = tmp_path / "mapping.json"
    extra.write_text("{}")
    before = input_manifest(d, extra=[extra])
    assert "mapping.json" in [f["name"] for f in before]
    (d / "sales.csv").write_text("a,b\n1,3\n")
    assert input_manifest(d, extra=[extra]) != before


def test_manifest_rejects_missing_folder(tmp_path):
    with pytest.raises(JournalError):
        input_manifest(tmp_path / "nope")


def test_seal_run_writes_header_first_then_payloads(tmp_path):
    d = _inputs(tmp_path)
    path = tmp_path / "ledger.jsonl"
    run = seal_run(path, input_manifest(d), [{"kind": "stockout", "sku": "s1"}],
                   code_version="abc123", params={"window": 24}, sealed_at="2026-12-18T00:00:00Z")
    lines = [json.loads(x) for x in path.read_text().splitlines()]
    assert len(lines) == 2
    header = json.loads(lines[0]["payload"])
    assert header["kind"] == "run_header" and header["code_version"] == "abc123"
    assert header["params"] == {"window": 24} and header["sealed_at"] == "2026-12-18T00:00:00Z"
    assert [f["name"] for f in header["inputs"]] == ["inventory.csv", "sales.csv"]
    assert lines[0]["prev_hash"] == GENESIS
    assert run.first_seq == 0 and run.last_hash == lines[-1]["hash"] and run.entries == 2


def test_second_run_appends_and_chains_onto_the_first(tmp_path):
    d = _inputs(tmp_path)
    path = tmp_path / "ledger.jsonl"
    first = seal_run(path, input_manifest(d), [{"n": 1}], code_version="v", sealed_at="t1")
    second = seal_run(path, input_manifest(d), [{"n": 2}, {"n": 3}], code_version="v", sealed_at="t2")
    led = load(path)
    assert len(led.entries) == 5 and led.verify()
    assert second.first_seq == 2
    assert led.entries[2].prev_hash == first.last_hash


def test_tampered_file_is_refused_and_not_extended(tmp_path):
    d = _inputs(tmp_path)
    path = tmp_path / "ledger.jsonl"
    seal_run(path, input_manifest(d), [{"lost": 100}], code_version="v", sealed_at="t")
    path.write_text(path.read_text().replace("100", "999"))
    tampered = path.read_text()
    with pytest.raises(JournalError, match="tamper"):
        seal_run(path, input_manifest(d), [{"n": 2}], code_version="v", sealed_at="t2")
    assert path.read_text() == tampered


def test_corrupt_line_is_reported(tmp_path):
    path = tmp_path / "ledger.jsonl"
    path.write_text("not json\n")
    with pytest.raises(JournalError, match="line 1"):
        load(path)


def test_load_missing_file_is_empty_ledger(tmp_path):
    assert load(tmp_path / "none.jsonl").entries == ()


def test_seal_run_defaults_timestamp_and_version(tmp_path):
    d = _inputs(tmp_path)
    path = tmp_path / "ledger.jsonl"
    seal_run(path, input_manifest(d), [])
    header = json.loads(json.loads(path.read_text().splitlines()[0])["payload"])
    assert header["sealed_at"].endswith("Z") and header["code_version"]


def test_verify_cli_passes_clean_file_and_fails_tampered(tmp_path, capsys):
    from vendor_operator.journal import main
    d = _inputs(tmp_path)
    path = tmp_path / "ledger.jsonl"
    seal_run(path, input_manifest(d), [{"lost": 100}], code_version="v", sealed_at="t1")
    seal_run(path, input_manifest(d), [], code_version="v", sealed_at="t2")
    assert main([str(path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["verified"] and out["entries"] == 3 and [r["sealed_at"] for r in out["runs"]] == ["t1", "t2"]
    path.write_text(path.read_text().replace("100", "101"))
    assert main([str(path)]) == 1
    (tmp_path / "bad.jsonl").write_text("{oops\n")
    assert main([str(tmp_path / "bad.jsonl")]) == 1


def test_manifest_rejects_missing_extra_file(tmp_path):
    d = _inputs(tmp_path)
    with pytest.raises(JournalError, match="not found"):
        input_manifest(d, extra=[tmp_path / "labels.csv"])


def test_append_survives_missing_trailing_newline(tmp_path):
    d = _inputs(tmp_path)
    path = tmp_path / "ledger.jsonl"
    seal_run(path, input_manifest(d), [{"n": 1}], code_version="v", sealed_at="t1")
    path.write_text(path.read_text().rstrip("\n"))
    seal_run(path, input_manifest(d), [{"n": 2}], code_version="v", sealed_at="t2")
    assert load(path).verify() and len(load(path).entries) == 4
