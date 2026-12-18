"""W2: ad-waste guard. Pause a campaign only in the out-of-stock city; resume
with hysteresis (higher OSA bar than the pause bar) plus a days-of-cover check.

Spend at risk is an estimate: the campaign's daily budget times the share of
the city's dark stores that are out of stock now. Platforms say they stop
serving ads where stock is gone, so this is budget exposed to a shrinking set
of stores, not proven waste; only the brand's own ad logs can prove waste."""

from __future__ import annotations

from dataclasses import dataclass

from .metrics import days_of_cover, index, osa
from .models import Campaign, Dataset, ProposedAction, Tier


@dataclass(frozen=True)
class Policy:
    pause_osa: float
    resume_osa: float
    resume_cover_days: float
    auto_budget_cap: float

    def __post_init__(self) -> None:
        if not 0 <= self.pause_osa < self.resume_osa <= 1:
            raise ValueError("need 0 <= pause_osa < resume_osa <= 1 (hysteresis)")
        if self.resume_cover_days < 0 or self.auto_budget_cap < 0:
            raise ValueError("cover days and budget cap must be non-negative")


def _tier(c: Campaign, policy: Policy, quality_ok: bool) -> Tier:
    if not quality_ok:
        return Tier.DRAFT_ONLY
    return Tier.AUTO if c.daily_budget <= policy.auto_budget_cap else Tier.APPROVAL


def plan(ds: Dataset, policy: Policy, quality_ok: bool,
         periods_per_day: float = 24.0) -> tuple[ProposedAction, ...]:
    views = index(ds)
    now = ds.hours - 1
    actions = []
    for c in ds.campaigns:
        view = views.get((c.sku_id, c.city))
        if view is None:
            continue
        osa_now = osa(view, now, now + 1)
        if c.active and osa_now < policy.pause_osa:
            out_share = 1 - osa_now
            actions.append(ProposedAction("pause_city", c.campaign_id, c.sku_id, c.city,
                                          _tier(c, policy, quality_ok),
                                          round(c.daily_budget * out_share, 2),
                                          f"OSA now {osa_now:.0%} < {policy.pause_osa:.0%}; "
                                          f"{out_share:.0%} of dark stores out of stock",
                                          daily_budget=c.daily_budget))
        elif not c.active and osa_now >= policy.resume_osa:
            cover = days_of_cover(view, now, periods_per_day)
            if cover >= policy.resume_cover_days:
                actions.append(ProposedAction("resume_city", c.campaign_id, c.sku_id, c.city,
                                              _tier(c, policy, quality_ok), c.daily_budget,
                                              f"OSA {osa_now:.0%}, {cover:.1f} days cover",
                                              daily_budget=c.daily_budget))
    return tuple(actions)
