import pytest

from vendor_operator.adguard import Policy, plan
from vendor_operator.models import Cause
from vendor_operator.rca import detect
from vendor_operator.recovery import ROUTES, build, render_markdown
from vendor_operator.simulate import generate

POLICY = Policy(pause_osa=0.8, resume_osa=0.9, resume_cover_days=2.0, auto_budget_cap=5000.0)


@pytest.fixture(scope="module")
def run():
    ds, truth = generate(n_cities=4, stores_per_city=6, n_skus=8, hours=72, seed=3)
    findings = detect(ds, osa_threshold=0.8, window_hours=24)
    actions = plan(ds, POLICY, quality_ok=True)
    return ds, truth, findings, actions


def test_every_cause_has_an_owner_and_a_next_step():
    assert set(ROUTES) == set(Cause)
    assert all(r.owner and r.next_step for r in ROUTES.values())


def test_each_stockout_becomes_one_routed_item(run):
    ds, truth, findings, actions = run
    st = build(ds, findings, actions, window_days=1.0)
    assert len(st.items) == len(findings) == 4
    for item in st.items:
        assert item.owner == ROUTES[item.cause].owner
        assert item.cause == truth[(item.sku_id, item.city)]


def test_totals_add_up_and_do_not_double_count(run):
    ds, _, findings, actions = run
    st = build(ds, findings, actions, window_days=1.0)
    assert st.lost_sales_inr == pytest.approx(sum(f.lost_sales_inr for f in findings))
    assert st.lost_sales_inr == pytest.approx(sum(st.by_cause.values()))
    pauses = [a for a in actions if a.action == "pause_city"]
    assert st.ad_spend_at_risk_inr_per_day == pytest.approx(sum(a.spend_at_risk_inr for a in pauses))
    assert st.total_found_inr == pytest.approx(st.lost_sales_inr + st.ad_spend_at_risk_inr_per_day * 1.0)


def test_po_shortfall_is_evidence_for_short_supply_only(run):
    ds, _, findings, actions = run
    st = build(ds, findings, actions, window_days=1.0)
    for item in st.items:
        if item.cause == Cause.PO_SHORT_SUPPLY:
            assert item.po_shortfall_units > 0
            assert item.po_fill_rate < 0.8
        else:
            assert item.po_shortfall_units == 0


def test_items_are_sealed_in_a_verifiable_ledger(run):
    ds, _, findings, actions = run
    a = build(ds, findings, actions, window_days=1.0)
    b = build(ds, findings, actions, window_days=1.0)
    assert a.ledger_verified
    assert len(a.proof_hash) == 64
    assert a.proof_hash == b.proof_hash  # same inputs, same proof


def test_guarantee_threshold(run):
    ds, _, findings, actions = run
    low = build(ds, findings, actions, window_days=1.0, guarantee_inr=1.0)
    high = build(ds, findings, actions, window_days=1.0, guarantee_inr=10**12)
    assert low.guarantee_met and not high.guarantee_met


def test_rejects_bad_inputs(run):
    ds, _, findings, actions = run
    with pytest.raises(ValueError):
        build(ds, findings, actions, window_days=0)
    with pytest.raises(ValueError):
        build(ds, findings, actions, window_days=1.0, guarantee_inr=-1)


def test_markdown_statement_leads_with_rupees_and_shows_proof(run):
    ds, _, findings, actions = run
    st = build(ds, findings, actions, window_days=1.0)
    md = render_markdown(st, brand="Acme Foods")
    assert md.startswith("# Acme Foods: rupees found")
    assert f"{st.proof_hash}" in md
    assert "found, not yet actioned" in md.lower()
    assert "measured recovered" in md.lower() and "## method" in md.lower()
    for item in st.items:
        assert item.owner in md and item.sku_id in md


def test_empty_run_is_honest():
    ds, _ = generate(n_cities=1, stores_per_city=3, n_skus=4, hours=24, seed=9)
    st = build(ds, (), (), window_days=1.0)
    assert st.items == () and st.total_found_inr == 0 and st.ledger_verified
    assert "no stockouts" in render_markdown(st, brand="X").lower()


def test_value_ladder_uses_trade_price_and_unit_cost_when_supplied(run):
    from dataclasses import replace
    ds, _, findings, actions = run
    skus = tuple(replace(k, trade_price=round(k.price * 0.75, 2), unit_cost=round(k.price * 0.5, 2))
                 if i % 2 == 0 else k for i, k in enumerate(ds.skus))
    st = build(replace(ds, skus=skus), findings, actions, window_days=1.0)
    priced = [it for it in st.items if it.lost_net_revenue_inr is not None]
    assert priced
    for it in priced:
        sku = next(k for k in skus if k.sku_id == it.sku_id)
        assert it.lost_net_revenue_inr == pytest.approx(it.lost_units * sku.trade_price, abs=0.01)
        assert it.lost_gross_margin_inr == pytest.approx(it.lost_units * (sku.trade_price - sku.unit_cost), abs=0.01)
        assert it.lost_gross_margin_inr < it.lost_net_revenue_inr < it.lost_sales_inr
    assert st.lost_net_revenue_inr == pytest.approx(sum(it.lost_net_revenue_inr for it in priced), abs=0.05)
    assert "of 4 lines" in st.margin_coverage
    assert "Gross margin" in render_markdown(st, "X")


def test_ladder_is_marked_not_supplied_without_margin_inputs(run):
    ds, _, findings, actions = run
    st = build(ds, findings, actions, window_days=1.0)
    assert st.lost_net_revenue_inr is None and st.lost_gross_margin_inr is None
    md = render_markdown(st, "X")
    assert "not supplied" in md and "unit_cost" in md


def test_lost_units_times_price_equals_lost_sales(run):
    ds, _, findings, _ = run
    price = {k.sku_id: k.price for k in ds.skus}
    for f in findings:
        assert f.lost_units * price[f.sku_id] == pytest.approx(f.lost_sales_inr, abs=1.0)
