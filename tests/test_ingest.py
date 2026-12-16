import csv

import pytest

from vendor_operator.ingest import IngestError, export_csv, load_csv
from vendor_operator.simulate import generate


def _ds():
    return generate(n_cities=2, stores_per_city=4, n_skus=5, hours=30, seed=4)[0]


def test_round_trip_through_csv(tmp_path):
    ds = _ds()
    export_csv(ds, tmp_path)
    loaded = load_csv(tmp_path)
    assert loaded == ds


def test_custom_column_names_via_mapping(tmp_path):
    ds = _ds()
    export_csv(ds, tmp_path)
    path = tmp_path / "inventory.csv"
    rows = list(csv.DictReader(path.open()))
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["Date", "Store ID", "Item Code", "SOH", "Units Sold"])
        w.writeheader()
        for r in rows:
            w.writerow({"Date": r["period"], "Store ID": r["store_id"], "Item Code": r["sku_id"],
                        "SOH": r["units_on_hand"], "Units Sold": r["units_sold"]})
    mapping = {"inventory": {"period": "Date", "store_id": "Store ID", "sku_id": "Item Code",
                             "units_on_hand": "SOH", "units_sold": "Units Sold"}}
    assert load_csv(tmp_path, mapping) == ds


def test_text_periods_such_as_dates_are_ordered(tmp_path):
    ds = _ds()
    export_csv(ds, tmp_path)
    path = tmp_path / "inventory.csv"
    rows = list(csv.DictReader(path.open()))
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        for r in rows:
            w.writerow({**r, "period": f"2026-12-{int(r['period']) + 1:02d}"})
    assert load_csv(tmp_path).snapshots == ds.snapshots


def test_missing_column_names_the_file_and_column(tmp_path):
    export_csv(_ds(), tmp_path)
    path = tmp_path / "purchase_orders.csv"
    text = path.read_text().replace("qty_delivered", "delivered_qty")
    path.write_text(text)
    with pytest.raises(IngestError, match="purchase_orders.csv.*qty_delivered"):
        load_csv(tmp_path)


def test_bad_number_reports_file_and_line(tmp_path):
    export_csv(_ds(), tmp_path)
    path = tmp_path / "skus.csv"
    lines = path.read_text().splitlines()
    lines[1] = lines[1].split(",")[0] + ",abc"
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(IngestError, match="skus.csv line 2"):
        load_csv(tmp_path)


def test_missing_file_is_reported(tmp_path):
    export_csv(_ds(), tmp_path)
    (tmp_path / "campaigns.csv").unlink()
    with pytest.raises(IngestError, match="campaigns.csv"):
        load_csv(tmp_path)


def test_optional_files_default_when_absent(tmp_path):
    ds = _ds()
    export_csv(ds, tmp_path)
    (tmp_path / "listings.csv").unlink()
    loaded = load_csv(tmp_path)
    assert loaded.listings == ()
