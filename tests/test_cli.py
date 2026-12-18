import json

import pytest

from vendor_operator.cli import main
from vendor_operator.ingest import export_csv
from vendor_operator.simulate import generate


def test_version(capsys):
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0 and "shelfguard" in capsys.readouterr().out


def test_demo_then_verify(tmp_path, capsys):
    assert main(["demo", "--out", str(tmp_path / "d")]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["stockouts"] == 4 and (tmp_path / "d" / "statement.html").exists()
    assert main(["verify", str(tmp_path / "d" / "ledger.jsonl")]) == 0
    with pytest.raises(SystemExit):
        main(["demo", "--out", str(tmp_path / "d")])


def test_analyze_writes_html_and_recheck_runs(tmp_path, capsys):
    ds, _ = generate(n_cities=2, stores_per_city=4, n_skus=5, hours=48, seed=1)
    export_csv(ds, tmp_path / "w1")
    led = tmp_path / "l.jsonl"
    assert main(["analyze", str(tmp_path / "w1"), "--ledger", str(led), "--html",
                 str(tmp_path / "s.html"), "--report", str(tmp_path / "s.md"), "--quiet"]) == 0
    assert "<table>" in (tmp_path / "s.html").read_text()
    ds2, _ = generate(n_cities=2, stores_per_city=4, n_skus=5, hours=48, seed=2)
    export_csv(ds2, tmp_path / "w2")
    assert main(["recheck", str(tmp_path / "w2"), "--ledger", str(led),
                 "--html", str(tmp_path / "r.html"), "--report", str(tmp_path / "r.md")]) == 0
    assert "recovery check" in (tmp_path / "r.md").read_text()


def test_errors_are_one_line_not_tracebacks(tmp_path, capsys):
    assert main(["analyze", str(tmp_path), "--quiet"]) == 1
    assert "error:" in capsys.readouterr().err


def test_scan_dry_run_passes_through(capsys):
    assert main(["scan", "--brand", "X", "--query", "y", "--dry-run", "--platforms", "zepto"]) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True
    assert main(["scan", "--brand", "X", "--query", "y", "--max-items", "0", "--dry-run"]) == 1
