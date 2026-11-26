"""The bounded release case shared by the presentation and written report."""
from dataclasses import replace

import pandas as pd

from .analytics import Filters
from .config import EXPERIMENT_START

PERIODS = ("Pre-release", "Post-release")
FOLLOWUP_END = EXPERIMENT_START - pd.Timedelta(days=1)


def validate_selection(filters):
    if filters.period not in PERIODS:
        raise ValueError("The release case accepts Pre-release and Post-release only.")
    if any((filters.segments, filters.markets, filters.channels, filters.statuses, filters.versions)):
        raise ValueError("The release case has only period and platform filters.")


def retention(a, filters=Filters(period="Post-release")):
    validate_selection(filters)
    return a.retention(filters, cohort_type="acquisition", followup_end=FOLLOWUP_END)


def platform_scope(filters):
    return ", ".join(filters.platforms) if filters.platforms else "All platforms"


def release_comparison(a, filters=Filters(period="Post-release")):
    """One selected population, or the overall/mobile/desktop comparison."""
    validate_selection(filters)
    comparison = a.release_comparison(filters, with_uncertainty=True)
    if filters.platforms:
        return comparison.loc[comparison.group.eq("All")].assign(group=platform_scope(filters)).reset_index(drop=True)
    return comparison


def signals(a, filters=Filters(period="Post-release")):
    """Descriptive release findings with no hidden persona or experiment result."""
    validate_selection(filters)
    comparison = release_comparison(a, filters)
    rows = []
    populations = comparison[comparison.group.ne("All")] if not filters.platforms else comparison
    for r in populations.itertuples():
        if min(r.pre_betslip_sessions, r.post_betslip_sessions) < 30:
            continue
        label = r.group
        rows.append(dict(title=f"{label}: {r.delta_pp:+.1f} pp conversion change",
                         detail=f"{r.pre_conversion:.1%} before → {r.post_conversion:.1%} after the release.",
                         evidence=f"Opened betslips: {r.pre_betslip_sessions:,} before / {r.post_betslip_sessions:,} after. "
                                  + (f"95% change interval: {r.ci_low_pp:+.1f} to {r.ci_high_pp:+.1f} pp." if pd.notna(r.ci_low_pp) else "Interval unavailable.")))
    friction = a.friction(replace(filters, period="Post-release"))
    odds = friction.loc[friction.behavior.eq("Odds changed")]
    if len(odds) and min(odds.iloc[0].abandoned_total, odds.iloc[0].completed_total) >= 30:
        r = odds.iloc[0]
        rows.append(dict(title=f"{platform_scope(filters)} · Odds changes: {r.difference_pp:+.1f} pp prevalence gap",
                         detail=f"Present in {r.abandoned_rate:.1%} of abandoned and {r.completed_rate:.1%} of completed betslips after release.",
                         evidence=f"{r.abandoned_with:,}/{r.abandoned_total:,} abandoned; {r.completed_with:,}/{r.completed_total:,} completed. Association alone does not establish the cause."))
    return rows


def example_sessions(a, filters, behavior="Odds changed", converted=False):
    """All matching examples in deterministic chronological order; no cherry-picking."""
    validate_selection(filters)
    flags = {"Odds changed": "has_odds_change", "Repeated selection removal (2+)": "repeated_removal",
             "Deposit failure": "deposit_failure", "Multiple price changes (2+)": "multiple_price_changes",
             "Long betslip duration (>120s)": "long_betslip"}
    frame = a.filtered_sessions(filters)
    mask = frame.has_betslip & ((frame.converted & ~frame.abandoned) if converted else (frame.abandoned & ~frame.converted))
    mask &= frame[flags[behavior]]
    return frame.loc[mask].sort_values(["session_start", "session_id"]).reset_index(drop=True)
