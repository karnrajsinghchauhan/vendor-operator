import pytest

from vendor_operator.calibrate import calibrate, confusion, load_labels
from vendor_operator.models import Cause
from vendor_operator.simulate import generate


def test_calibration_finds_thresholds_that_reproduce_labels():
    ds, truth = generate(n_cities=6, stores_per_city=8, n_skus=8, hours=72, seed=5)
    result = calibrate(ds, truth, window=24)
    assert result.accuracy == 1.0
    assert result.labelled == len(truth)
    assert 0 < result.fill_threshold <= 1
    assert result.spike_ratio > 1


def test_calibration_beats_a_bad_starting_point():
    ds, truth = generate(n_cities=6, stores_per_city=8, n_skus=8, hours=72, seed=5)
    from vendor_operator.rca import detect
    bad = detect(ds, osa_threshold=0.8, window_hours=24, fill_threshold=0.3, spike_ratio=10.0)
    bad_acc = sum({(f.sku_id, f.city): f.cause for f in bad}.get(k) == v for k, v in truth.items()) / len(truth)
    assert bad_acc < 1.0
    assert calibrate(ds, truth, window=24).accuracy > bad_acc


def test_confusion_counts_true_vs_predicted():
    truth = {("a", "x"): Cause.DEMAND_SPIKE, ("b", "x"): Cause.LISTING_ISSUE}
    predicted = {("a", "x"): Cause.DARK_STORE_DEPLETION, ("b", "x"): Cause.LISTING_ISSUE}
    m = confusion(truth, predicted)
    assert m[("demand_spike", "dark_store_depletion")] == 1
    assert m[("listing_issue", "listing_issue")] == 1
    assert sum(m.values()) == 2


def test_unlabelled_detection_is_counted_as_missed():
    truth = {("a", "x"): Cause.DEMAND_SPIKE}
    assert confusion(truth, {})[("demand_spike", "not_detected")] == 1


def test_load_labels_validates_causes(tmp_path):
    p = tmp_path / "labels.csv"
    p.write_text("sku_id,city,cause\nsku1,city0,po_short_supply\n")
    assert load_labels(p) == {("sku1", "city0"): Cause.PO_SHORT_SUPPLY}
    p.write_text("sku_id,city,cause\nsku1,city0,aliens\n")
    with pytest.raises(ValueError, match="line 2"):
        load_labels(p)


def test_calibrate_requires_labels():
    ds, _ = generate(n_cities=2, stores_per_city=4, n_skus=5, hours=48, seed=1)
    with pytest.raises(ValueError):
        calibrate(ds, {}, window=24)


def test_leave_one_out_accuracy_and_recall_are_reported():
    from vendor_operator.calibrate import calibrate
    from vendor_operator.simulate import generate
    ds, truth = generate(n_cities=4, stores_per_city=6, n_skus=8, hours=72, seed=3)
    cal = calibrate(ds, truth, window=24)
    assert cal.loo_accuracy is not None and 0 <= cal.loo_accuracy <= cal.accuracy
    assert set(cal.recall_by_cause) == {c.value for c in truth.values()}
    one = dict([next(iter(truth.items()))])
    assert calibrate(ds, one, window=24).loo_accuracy is None
