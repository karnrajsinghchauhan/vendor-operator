"""W2: ad-waste guard. Pause a campaign only in the out-of-stock city; resume
with hysteresis (higher OSA bar than the pause bar) plus a days-of-cover check."""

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


def plan(ds: Dataset, policy: Policy, quality_ok: bool) -> tuple[ProposedAction, ...]:
    views = index(ds)
    now = ds.hours - 1
    baseline_end = max(1, ds.hours // 3)
    actions = []
    for c in ds.campaigns:
        view = views.get((c.sku_id, c.city))
        if view is None:
            continue
        osa_now = osa(view, now, now + 1)
        if c.active and osa_now < policy.pause_osa:
            actions.append(ProposedAction("pause_city", c.campaign_id, c.sku_id, c.city,
                                          _tier(c, policy, quality_ok), c.daily_budget,
                                          f"OSA now {osa_now:.0%} < {policy.pause_osa:.0%}"))
        elif not c.active and osa_now >= policy.resume_osa:
            cover = days_of_cover(view, now, baseline_end)
            if cover >= policy.resume_cover_days:
                actions.append(ProposedAction("resume_city", c.campaign_id, c.sku_id, c.city,
                                              _tier(c, policy, quality_ok), c.daily_budget,
                                              f"OSA {osa_now:.0%}, {cover:.1f} days cover"))
    return tuple(actions)
