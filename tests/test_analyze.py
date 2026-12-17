import json

from vendor_operator.analyze import analyze
from vendor_operator.ingest import export_csv
from vendor_operator.simulate import generate


def test_analyze_runs_all_workflows_on_an_export_folder(tmp_path):
    ds, truth = generate(n_cities=4, stores_per_city=6, n_skus=8, hours=72, seed=3)
    export_csv(ds, tmp_path)
    labels = tmp_path / "labels.csv"
    labels.write_text("sku_id,city,cause\n" + "".join(f"{s},{c},{v.value}\n" for (s, c), v in truth.items()))

    result = analyze(tmp_path, window=24, labels_path=labels)

    assert result["quality"]["ok"]
    assert len(result["stockouts"]) == 4
    assert result["calibration"]["accuracy"] == 1.0
    assert result["ledger_verified"]
    assert all(a["dry_run"] for a in result["actions"])
    json.dumps(result)  # must be serialisable for the report/CLI


def test_analyze_without_labels_skips_calibration(tmp_path):
    ds, _ = generate(n_cities=2, stores_per_city=4, n_skus=5, hours=48, seed=1)
    export_csv(ds, tmp_path)
    assert analyze(tmp_path, window=24)["calibration"] is None


def test_analyze_reads_a_mapping_file(tmp_path):
    ds, _ = generate(n_cities=2, stores_per_city=4, n_skus=5, hours=48, seed=1)
    export_csv(ds, tmp_path)
    inv = tmp_path / "inventory.csv"
    inv.write_text(inv.read_text().replace("units_on_hand", "SOH", 1))
    mapping = tmp_path / "mapping.json"
    mapping.write_text(json.dumps({"inventory": {"units_on_hand": "SOH"}}))
    assert analyze(tmp_path, window=24, mapping_path=mapping)["quality"]["ok"]


def test_analyze_produces_a_rupees_found_statement(tmp_path):
    ds, _ = generate(n_cities=4, stores_per_city=6, n_skus=8, hours=72, seed=3)
    export_csv(ds, tmp_path)
    result = analyze(tmp_path, window=24, periods_per_day=24)
    rec = result["recovery"]
    assert rec["total_found_inr"] > 0
    assert rec["ledger_verified"] and len(rec["proof_hash"]) == 64
    assert len(rec["items"]) == len(result["stockouts"])
    json.dumps(result)


def test_cli_writes_the_statement(tmp_path, monkeypatch, capsys):
    from vendor_operator import analyze as cli
    ds, _ = generate(n_cities=2, stores_per_city=4, n_skus=5, hours=48, seed=1)
    export_csv(ds, tmp_path)
    report = tmp_path / "statement.md"
    monkeypatch.setattr("sys.argv", ["analyze", str(tmp_path), "--brand", "Acme", "--report", str(report)])
    cli.main()
    assert report.read_text().startswith("# Acme: rupees found")
    assert json.loads(capsys.readouterr().out)["recovery"]["proof_hash"]
