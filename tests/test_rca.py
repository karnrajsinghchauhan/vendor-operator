from dataclasses import replace

from vendor_operator.models import Cause, Listing
from vendor_operator.rca import detect
from vendor_operator.simulate import generate


def _run(seed=3):
    ds, truth = generate(n_cities=4, stores_per_city=6, n_skus=8, hours=72, seed=seed)
    return ds, truth, detect(ds, osa_threshold=0.8, window_hours=24)


def test_every_planted_stockout_is_detected():
    _, truth, findings = _run()
    found = {(f.sku_id, f.city) for f in findings}
    assert set(truth) <= found


def test_healthy_sku_cities_are_not_flagged():
    _, truth, findings = _run()
    assert {(f.sku_id, f.city) for f in findings} == set(truth)


def test_root_cause_matches_planted_cause():
    _, truth, findings = _run()
    for f in findings:
        assert f.cause == truth[(f.sku_id, f.city)], f


def test_root_cause_holds_across_seeds():
    for seed in range(10):
        _, truth, findings = _run(seed)
        assert {(f.sku_id, f.city): f.cause for f in findings} == truth, seed


def test_root_cause_holds_with_short_history_at_scale():
    # Regression: 48h history diluted the demand-spike signal (ratio 1.99 < 2.0).
    ds, truth = generate(n_cities=40, stores_per_city=30, n_skus=8, hours=48, seed=3)
    findings = detect(ds, osa_threshold=0.8, window_hours=24)
    assert {(f.sku_id, f.city): f.cause for f in findings} == truth


def test_intraday_trigger_catches_a_stockout_that_began_late_in_the_window():
    # Regression: seed 16 spike sold out at ~hour 44 of 48, so 24h OSA stayed >= 80%.
    ds, truth = generate(n_cities=10, stores_per_city=20, n_skus=8, hours=48, seed=16)
    findings = detect(ds, osa_threshold=0.8, window_hours=24)
    assert {(f.sku_id, f.city): f.cause for f in findings} == truth


def test_findings_ranked_by_lost_sales_and_carry_evidence():
    _, _, findings = _run()
    losses = [f.lost_sales_inr for f in findings]
    assert losses == sorted(losses, reverse=True)
    assert all(f.lost_sales_inr > 0 for f in findings)
    assert all("oos_store_share" in f.evidence and "fill_rate" in f.evidence for f in findings)


def test_inactive_listing_wins_over_other_causes():
    ds, truth = generate(n_cities=4, stores_per_city=6, n_skus=8, hours=72, seed=3)
    (sku, city), = [k for k, v in truth.items() if v == Cause.PO_SHORT_SUPPLY]
    listings = tuple(
        Listing(l.sku_id, l.city, False) if (l.sku_id, l.city) == (sku, city) else l
        for l in ds.listings
    )
    findings = detect(replace(ds, listings=listings), osa_threshold=0.8, window_hours=24)
    by_key = {(f.sku_id, f.city): f for f in findings}
    assert by_key[(sku, city)].cause == Cause.LISTING_ISSUE
