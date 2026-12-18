import pytest
from dataclasses import replace

from vendor_operator.adguard import Policy, plan
from vendor_operator.models import Campaign, Tier
from vendor_operator.simulate import generate

POLICY = Policy(pause_osa=0.8, resume_osa=0.9, resume_cover_days=2.0, auto_budget_cap=5000.0)


def _ds():
    return generate(n_cities=4, stores_per_city=6, n_skus=8, hours=72, seed=3)


def test_pauses_active_campaigns_on_out_of_stock_cities_only():
    ds, truth = _ds()
    actions = plan(ds, POLICY, quality_ok=True)
    paused = {(a.sku_id, a.city) for a in actions if a.action == "pause_city"}
    # every planted stockout that is still out of stock now has a campaign -> paused
    assert paused and paused <= set(truth)
    healthy = {(c.sku_id, c.city) for c in ds.campaigns} - set(truth)
    assert not paused & healthy


def test_tier_depends_on_budget_cap():
    ds, _ = _ds()
    actions = plan(ds, POLICY, quality_ok=True)
    for a in actions:
        budget = next(c.daily_budget for c in ds.campaigns if c.campaign_id == a.campaign_id)
        expected = Tier.AUTO if budget <= POLICY.auto_budget_cap else Tier.APPROVAL
        assert a.tier == expected


def test_quality_block_downgrades_everything_to_draft():
    ds, _ = _ds()
    actions = plan(ds, POLICY, quality_ok=False)
    assert actions and all(a.tier == Tier.DRAFT_ONLY for a in actions)


def test_spend_at_risk_is_reported():
    ds, _ = _ds()
    assert all(a.spend_at_risk_inr > 0 for a in plan(ds, POLICY, quality_ok=True))


def test_resume_needs_osa_and_cover_with_hysteresis():
    ds, truth = _ds()
    healthy = sorted({(c.sku_id, c.city) for c in ds.campaigns} - set(truth))[0]
    stopped = tuple(
        replace(c, active=False) if (c.sku_id, c.city) == healthy else c for c in ds.campaigns
    )
    actions = plan(replace(ds, campaigns=stopped), POLICY, quality_ok=True)
    assert any(a.action == "resume_city" and (a.sku_id, a.city) == healthy for a in actions)

    strict = Policy(pause_osa=0.8, resume_osa=0.9, resume_cover_days=10_000.0, auto_budget_cap=5000.0)
    actions = plan(replace(ds, campaigns=stopped), strict, quality_ok=True)
    assert not any(a.action == "resume_city" and (a.sku_id, a.city) == healthy for a in actions)


def test_paused_out_of_stock_campaign_is_not_resumed():
    ds, truth = _ds()
    stopped = tuple(
        replace(c, active=False) if (c.sku_id, c.city) in truth else c for c in ds.campaigns
    )
    actions = plan(replace(ds, campaigns=stopped), POLICY, quality_ok=True)
    assert not any(a.action == "resume_city" for a in actions if (a.sku_id, a.city) in truth)


def test_policy_rejects_inverted_thresholds():
    import pytest

    with pytest.raises(ValueError):
        Policy(pause_osa=0.9, resume_osa=0.8, resume_cover_days=2.0, auto_budget_cap=1.0)


def test_unknown_campaign_sku_is_ignored():
    ds, _ = _ds()
    ghost = Campaign("ghost", "nope", ds.stores[0].city, 100.0, True)
    actions = plan(replace(ds, campaigns=ds.campaigns + (ghost,)), POLICY, quality_ok=True)
    assert all(a.campaign_id != "ghost" for a in actions)


def test_spend_at_risk_is_budget_times_share_of_stores_out():
    ds, _ = _ds()
    for a in plan(ds, POLICY, quality_ok=True):
        if a.action != "pause_city":
            continue
        assert 0 < a.spend_at_risk_inr <= a.daily_budget
        assert "of dark stores out of stock" in a.reason


def test_days_of_cover_scales_with_periods_per_day():
    from vendor_operator.metrics import days_of_cover, index
    ds, _ = _ds()
    view = next(iter(index(ds).values()))
    hourly = days_of_cover(view, ds.hours - 1, 24)
    daily = days_of_cover(view, ds.hours - 1, 1)
    assert daily == pytest.approx(hourly * 24)
    with pytest.raises(ValueError):
        days_of_cover(view, 0, 0)
