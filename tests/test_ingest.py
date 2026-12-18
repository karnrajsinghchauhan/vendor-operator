import csv
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from vendor_operator.ingest import IngestError, export_csv, load_csv
from vendor_operator.simulate import generate


def _ds():
    return generate(n_cities=2, stores_per_city=4, n_skus=5, hours=30, seed=4)[0]


def _same(loaded, ds):
    return replace(loaded, data_age_hours=0.0, freshness_source="not measured") == ds


def test_round_trip_through_csv(tmp_path):
    ds = _ds()
    export_csv(ds, tmp_path)
    loaded = load_csv(tmp_path)
    assert _same(loaded, ds)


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
    assert _same(load_csv(tmp_path, mapping), ds)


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


def test_gaps_in_integer_periods_keep_later_periods_in_range(tmp_path):
    ds = _ds()
    export_csv(ds, tmp_path)
    path = tmp_path / "inventory.csv"
    lines = path.read_text().splitlines()
    kept = [lines[0]] + [l for l in lines[1:] if l.split(",")[0] not in {"10", "11"}]
    path.write_text("\n".join(kept) + "\n")
    loaded = load_csv(tmp_path)
    assert loaded.hours == ds.hours
    assert max(s.hour for s in loaded.snapshots) == ds.hours - 1


def test_freshness_from_iso_periods_is_measured_in_ist(tmp_path):
    ds = _ds()
    export_csv(ds, tmp_path)
    path = tmp_path / "inventory.csv"
    text = path.read_text()
    for h in range(ds.hours):
        text = text.replace(f"\n{h},", f"\n2026-12-{h // 24 + 1:02d}T{h % 24:02d}:00,")
    path.write_text(text)
    now = datetime(2026, 12, 2, 5 + 6, 30, tzinfo=timezone.utc)  # 17:00 IST on Dec 2
    loaded = load_csv(tmp_path, now=now)
    assert loaded.data_age_hours == 12.0  # last period is 05:00 IST on Dec 2
    assert loaded.freshness_source.startswith("last period")


def test_freshness_falls_back_to_file_time(tmp_path):
    export_csv(_ds(), tmp_path)
    loaded = load_csv(tmp_path)
    assert loaded.freshness_source == "inventory.csv file time" and loaded.data_age_hours < 1


def test_optional_margin_columns_are_read(tmp_path):
    export_csv(_ds(), tmp_path)
    path = tmp_path / "skus.csv"
    rows = [l.split(",")[:2] for l in path.read_text().splitlines()[1:]]
    out = ["sku_id,price,trade_price,unit_cost", ",".join(rows[0]) + ",70,40"]
    out += [",".join(r) + ",," for r in rows[1:]]
    path.write_text("\n".join(out) + "\n")
    skus = load_csv(tmp_path).skus
    assert (skus[0].trade_price, skus[0].unit_cost) == (70.0, 40.0)
    assert skus[1].trade_price is None


def test_negative_price_and_empty_inventory_are_rejected(tmp_path):
    export_csv(_ds(), tmp_path)
    skus = tmp_path / "skus.csv"
    skus.write_text("sku_id,price\nsku0,-5\n")
    with pytest.raises(IngestError, match="negative"):
        load_csv(tmp_path)
    export_csv(_ds(), tmp_path)
    (tmp_path / "inventory.csv").write_text("period,store_id,sku_id,units_on_hand,units_sold\n")
    with pytest.raises(IngestError, match="no rows"):
        load_csv(tmp_path)
