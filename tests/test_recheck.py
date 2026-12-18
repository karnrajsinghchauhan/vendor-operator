from dataclasses import replace

import pytest

from vendor_operator.analyze import analyze
from vendor_operator.ingest import export_csv
from vendor_operator.journal import load
from vendor_operator.models import Listing
from vendor_operator.recheck import RecheckError, recheck, render_markdown
from vendor_operator.simulate import generate


def _fixed(ds, keep_broken):
    """The next export: every stockout fixed except `keep_broken` (sku, city)."""
    city_of = {s.store_id: s.city for s in ds.stores}
    snaps = tuple(s if (s.sku_id, city_of[s.store_id]) == keep_broken
                  else replace(s, units_on_hand=max(s.units_on_hand, 20)) for s in ds.snapshots)
    listings = tuple(l if (l.sku_id, l.city) == keep_broken else Listing(l.sku_id, l.city, True)
                     for l in ds.listings)
    return replace(ds, snapshots=snaps, listings=listings)


@pytest.fixture
def setup(tmp_path):
    ds, truth = generate(n_cities=4, stores_per_city=6, n_skus=8, hours=72, seed=3)
    export_csv(ds, tmp_path / "week1")
    ledger = tmp_path / "ledger.jsonl"
    claim = analyze(tmp_path / "week1", window=24, ledger_path=ledger)
    broken = max(truth, key=lambda k: k[0])
    export_csv(_fixed(ds, broken), tmp_path / "week2")
    return tmp_path, ledger, claim, broken


def test_recheck_marks_fixed_lines_resolved_and_seals_after_the_claim(setup):
    tmp, ledger, claim, broken = setup
    r = recheck(ledger, tmp / "week2")
    assert len(r.items) == len(claim["stockouts"]) == 4
    assert r.resolved == 3 and r.still_out == 1
    still = next(i for i in r.items if i.status == "still_out")
    assert (still.sku_id, still.city) == broken and still.now_lost_sales_inr > 0
    resolved_loss = sum(i.prior_lost_sales_inr for i in r.items if i.status == "resolved")
    assert r.modelled_recovered_inr_per_day == pytest.approx(resolved_loss / 1.0, abs=0.01)
    assert r.run_seal["first_seq"] == claim["run_seal"]["entries"]
    led = load(ledger)
    assert led.verify() and '"mode": "recheck"' in led.entries[r.run_seal["first_seq"]].payload
    md = render_markdown(r, "Acme")
    assert "3 of 4 stockouts resolved" in md and "Modelled recovery" in md


def test_recheck_refuses_the_same_export(setup):
    tmp, ledger, _, _ = setup
    with pytest.raises(RecheckError, match="same export"):
        recheck(ledger, tmp / "week1")


def test_recheck_needs_a_ledger_with_a_claim(tmp_path):
    with pytest.raises(RecheckError, match="empty"):
        recheck(tmp_path / "none.jsonl", tmp_path)


def test_recheck_refuses_a_tampered_ledger(setup):
    tmp, ledger, _, _ = setup
    ledger.write_text(ledger.read_text().replace("po_short_supply", "demand_spike", 1))
    with pytest.raises(RecheckError, match="verify"):
        recheck(ledger, tmp / "week2")


def test_recheck_checks_the_latest_analyze_run_not_a_recheck(setup):
    tmp, ledger, claim, _ = setup
    recheck(ledger, tmp / "week2")
    again = recheck(ledger, tmp / "week2", seal=False)
    assert again.against_seq == claim["run_seal"]["first_seq"]
    assert again.run_seal is None
