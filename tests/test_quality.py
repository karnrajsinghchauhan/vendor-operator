from dataclasses import replace

from vendor_operator.models import Snapshot
from vendor_operator.quality import check
from vendor_operator.simulate import generate


def _ds():
    ds, _ = generate(n_cities=3, stores_per_city=4, n_skus=6, hours=48, seed=2)
    return ds


def test_clean_dataset_passes():
    report = check(_ds(), max_age_hours=6)
    assert report.ok
    assert report.issues == ()


def test_stale_data_blocks_actions():
    report = check(replace(_ds(), data_age_hours=9), max_age_hours=6)
    assert not report.ok
    assert any("stale" in i for i in report.issues)


def test_a_few_missing_rows_warn_but_do_not_block():
    ds = _ds()
    report = check(replace(ds, snapshots=ds.snapshots[:-10]), max_age_hours=6)
    assert report.ok
    assert any("missing" in w for w in report.warnings)


def test_many_missing_rows_block():
    ds = _ds()
    cut = len(ds.snapshots) // 10
    report = check(replace(ds, snapshots=ds.snapshots[:-cut]), max_age_hours=6)
    assert not report.ok
    assert any("missing" in i for i in report.issues)


def test_negative_values_are_reported():
    ds = _ds()
    bad = Snapshot(hour=0, store_id=ds.stores[0].store_id, sku_id=ds.skus[0].sku_id,
                   units_on_hand=-1, units_sold=0)
    report = check(replace(ds, snapshots=(bad,) + ds.snapshots[1:]), max_age_hours=6)
    assert not report.ok
    assert any("negative" in i for i in report.issues)


def test_unknown_references_are_reported():
    ds = _ds()
    ghost = Snapshot(hour=0, store_id="ghost", sku_id=ds.skus[0].sku_id,
                     units_on_hand=1, units_sold=0)
    report = check(replace(ds, snapshots=(ghost,) + ds.snapshots[1:]), max_age_hours=6)
    assert not report.ok
    assert any("unknown" in i for i in report.issues)


def test_duplicate_rows_are_reported():
    ds = _ds()
    report = check(replace(ds, snapshots=(ds.snapshots[0],) + ds.snapshots[:-1]), max_age_hours=6)
    assert not report.ok
    assert any("duplicate" in i for i in report.issues)
