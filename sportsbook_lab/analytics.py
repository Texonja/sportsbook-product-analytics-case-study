"""Session-level product analytics over synthetic, explicitly instrumented events.

DuckDB retains the event source; pandas holds compact session facts. Every public
method is empty-safe. Rate denominators and time windows are explicit rather than
being inferred from whatever rows happen to remain in a chart.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from collections import OrderedDict
import hashlib
import json
from pathlib import Path
from math import sqrt
from threading import Lock

import duckdb
import numpy as np
import pandas as pd

from .config import (
    APP_VERSIONS, DATA_START, DATA_END, RELEASE_DATE,
    PRE_START, PRE_END, POST_START, POST_END, EXPERIMENT_START, EXPERIMENT_END,
)

PERIODS = ["Pre-release", "Post-release", "Experiment", "All activity"]
FUNNEL_STEPS = (
    "event_opened", "market_selected", "selection_added", "betslip_opened",
    "bet_placement_started", "bet_placed",
)
DIMENSIONS = (
    "platform", "player_segment", "market", "acquisition_channel",
    "new_vs_returning", "app_version",
)
EVENT_NAMES = (
    "registration_started", "registration_completed", "login", "deposit_started",
    "deposit_completed", "sportsbook_opened", "sport_selected", *FUNNEL_STEPS,
    "odds_changed", "selection_removed", "deposit_failed", "betslip_abandoned",
    "session_ended",
)
_SESSION_CACHE = OrderedDict()
_SESSION_CACHE_LOCK = Lock()
_RELEASE_CI_CACHE = OrderedDict()


def _holm(p_values):
    """Holm adjustment; unestimable tests remain in the declared family budget."""
    result = [None] * len(p_values)
    valid = sorted((float(p), i) for i, p in enumerate(p_values) if p is not None and np.isfinite(p))
    previous = 0.0
    for rank, (p, i) in enumerate(valid):
        previous = max(previous, min(1.0, p * (len(p_values) - rank)))
        result[i] = previous
    return result


@dataclass(frozen=True)
class Filters:
    period: str = "All activity"
    platforms: tuple = ()
    segments: tuple = ()
    markets: tuple = ()
    channels: tuple = ()
    statuses: tuple = ()
    versions: tuple = ()


def _wilson(successes: int, total: int) -> tuple[float | None, float | None]:
    from scipy.stats import norm
    if total <= 0:
        return None, None
    p = successes / total
    z = float(norm.ppf(0.975))
    den = 1 + z * z / total
    center = (p + z * z / (2 * total)) / den
    half = z * sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / den
    return max(0.0, center - half), min(1.0, center + half)


def compare_proportions(a_conversions, a_users, b_conversions, b_users) -> dict:
    """B minus A: Wilson/Newcombe 95% CI and two-sided pooled z test.

    Relative uplift is a fraction. Absolute uplift and its interval are percentage
    points. A missing arm has no estimable effect; equal all-zero/all-one arms
    have p=1, and a nonzero Wilson interval width (not false precision). Fisher's
    exact test replaces the z test when any expected 2x2 cell has fewer than 5.
    """
    values = (a_conversions, a_users, b_conversions, b_users)
    from scipy.stats import fisher_exact, norm
    if any(int(v) != v or v < 0 for v in values):
        raise ValueError("Counts must be nonnegative integers.")
    if a_conversions > a_users or b_conversions > b_users:
        raise ValueError("Conversions cannot exceed users.")
    empty = dict(absolute_uplift_pp=None, relative_uplift=None, ci_low_pp=None,
                 ci_high_pp=None, p_value=None, significant=False,
                 inference_method="Not estimable", expected_count_min=None,
                 low_expected_counts=False)
    if not a_users or not b_users:
        return empty
    pa, pb = a_conversions / a_users, b_conversions / b_users
    la, ua = _wilson(a_conversions, a_users)
    lb, ub = _wilson(b_conversions, b_users)
    delta = pb - pa
    low = delta - sqrt((pb - lb) ** 2 + (ua - pa) ** 2)
    high = delta + sqrt((ub - pb) ** 2 + (pa - la) ** 2)
    pooled = (a_conversions + b_conversions) / (a_users + b_users)
    se = sqrt(pooled * (1 - pooled) * (1 / a_users + 1 / b_users))
    expected_min = min(a_users * pooled, a_users * (1-pooled),
                       b_users * pooled, b_users * (1-pooled))
    sparse = expected_min < 5
    if sparse:
        p_value = float(fisher_exact([[a_conversions, a_users-a_conversions],
                                      [b_conversions, b_users-b_conversions]],
                                     alternative="two-sided").pvalue)
    else:
        p_value = float(2 * norm.sf(abs(delta / se))) if se else 1.0
    return dict(absolute_uplift_pp=100 * delta,
                relative_uplift=delta / pa if pa else None,
                ci_low_pp=100 * low, ci_high_pp=100 * high,
                p_value=p_value, significant=p_value < .05,
                inference_method="Fisher exact" if sparse else "Pooled two-proportion z test",
                expected_count_min=float(expected_min), low_expected_counts=sparse)


class Analytics:
    """One connection per app run; call close() after rendering all queries."""

    def __init__(self, users: pd.DataFrame | str | Path,
                 events: pd.DataFrame | str | Path, *, observation_start=None,
                 observation_end=None, connection_config=None, cache_session_facts=True):
        self.con = duckdb.connect(":memory:", config=connection_config or {})
        self._cache = {}
        self.users = (users.copy() if isinstance(users, pd.DataFrame)
                      else pd.read_parquet(users))
        self.con.register("raw_users", self.users)
        source_key = None
        metadata = {}
        if isinstance(events, pd.DataFrame):
            self.con.register("raw_events", events)
            metadata = events.attrs
        else:
            source = Path(events).resolve()
            stat = source.stat()
            source_key = (str(source), stat.st_mtime_ns, stat.st_size)
            self.con.read_parquet(str(source)).create_view("raw_events")
            manifest = source.parent / "manifest.json"
            if manifest.is_file():
                try:
                    declared = json.loads(manifest.read_text(encoding="utf-8"))
                    record = declared.get("files", {}).get("events", {})
                    if source.name == "events.parquet" and record.get("bytes") == stat.st_size:
                        digest = hashlib.sha256()
                        with source.open("rb") as handle:
                            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                                digest.update(chunk)
                        if digest.hexdigest() == record.get("sha256"):
                            metadata = declared.get("configuration", {})
                except (OSError, ValueError, TypeError):
                    pass
        self._source_key = source_key
        declared_start = observation_start if observation_start is not None else metadata.get("observation_start", metadata.get("data_start"))
        declared_end = observation_end if observation_end is not None else metadata.get("observation_end", metadata.get("data_end"))
        self.observation_start = pd.Timestamp(declared_start).normalize() if declared_start is not None else DATA_START
        self.observation_end = pd.Timestamp(declared_end).normalize() if declared_end is not None else None
        if self.observation_end is not None and self.observation_end < self.observation_start:
            raise ValueError("Observation end must not precede observation start.")
        self.observation_definition = (
            f"Complete calendar-day capture declared from {self.observation_start.date()} through {self.observation_end.date()}; exact-day returns use this interval."
            if self.observation_end is not None else
            "Complete capture boundary is unknown. Retention maturity is not inferred from the last event: all retention denominators are unavailable until explicit observation bounds are supplied.")
        self.metric_policy = ("Rows without event/user/session IDs or timestamps are excluded; repeated event IDs are counted once. "
                              "Other malformed event sequences are surfaced by raw-source quality checks, not silently repaired. "
                              "Aggregate conclusions require those checks to pass; a valid funnel must complete ordered prerequisites in one session. "
                              "Acquisition cohorts additionally require the registered acquisition timestamp to match an observed anchor session.")
        # Analytics de-duplicates event IDs before deriving metrics. Quality still
        # inspects the original source so ingestion mistakes remain visible.
        event_query = """
            SELECT * FROM raw_events
            WHERE event_id IS NOT NULL AND user_id IS NOT NULL
              AND session_id IS NOT NULL AND timestamp IS NOT NULL
              AND trim(CAST(event_id AS VARCHAR))!='' AND trim(CAST(user_id AS VARCHAR))!=''
              AND trim(CAST(session_id AS VARCHAR))!=''
            QUALIFY ROW_NUMBER() OVER (PARTITION BY event_id
                                      ORDER BY timestamp, session_id, event_name)=1
        """
        # Cache only immutable facts, never a DuckDB connection. App reruns and
        # sessions get separate connections; a replaced Parquet invalidates facts.
        with _SESSION_CACHE_LOCK:
            cached = _SESSION_CACHE.get(source_key) if source_key and cache_session_facts else None
            if cached is not None:
                _SESSION_CACHE.move_to_end(source_key)
                self.sessions = cached.copy(deep=True)
                self.con.execute("CREATE TEMP VIEW events AS " + event_query)
                self.con.register("session_facts", self.sessions)
            else:
                self.con.execute("CREATE TEMP TABLE events AS " + event_query)
                self._build_sessions()
                self.sessions = self.con.execute("SELECT * FROM session_facts").df()
                if source_key and cache_session_facts:
                    _SESSION_CACHE[source_key] = self.sessions.copy(deep=True)
                    while len(_SESSION_CACHE) > 2:
                        _SESSION_CACHE.popitem(last=False)
        self.sessions["session_date"] = self.sessions["session_start"].dt.normalize()
        self.sessions["device_group"] = np.where(
            self.sessions["platform"].eq("Desktop Web"), "Desktop", "Mobile")
        self._first_sessions = (self.sessions.sort_values(["session_start", "session_id"])
                                .drop_duplicates("user_id"))
        # Registration metadata is authoritative: an existing user's first row
        # in a left-truncated extract is not a new acquisition.
        acquisition = self.users[["user_id", "acquired_at"]].drop_duplicates("user_id").copy()
        acquisition["acquired_at"] = pd.to_datetime(acquisition["acquired_at"])
        self._acquisition_sessions = self._first_sessions.merge(
            acquisition, left_on=["user_id", "session_start"], right_on=["user_id", "acquired_at"], how="inner")
        observed = self.sessions.loc[self.sessions.session_date.ge(self.observation_start)]
        if self.observation_end is not None:
            observed = observed.loc[observed.session_date.le(self.observation_end)]
        self._activity_days = pd.MultiIndex.from_frame(
            observed[["user_id", "session_date"]].drop_duplicates())

    def _build_sessions(self):
        dimensions = ["user_id", *DIMENSIONS, "experiment_variant"]
        first_values = ",\n".join(
            f"first({c} ORDER BY timestamp, event_id) AS {c}" for c in dimensions)
        self.con.execute(f"""
            CREATE TEMP TABLE session_base AS
            SELECT session_id, {first_values},
              min(timestamp) AS session_start, max(timestamp) AS session_end,
              CAST(min(timestamp) AS DATE) AS session_date,
              count(*) AS event_count,
              min(timestamp) FILTER (WHERE event_name='betslip_opened') AS betslip_opened_at,
              count(*) FILTER (WHERE event_name='betslip_opened') > 0 AS has_betslip,
              count(*) FILTER (WHERE event_name='bet_placed') > 0 AS converted,
              count(*) FILTER (WHERE event_name='betslip_abandoned') > 0 AS abandoned,
              count(*) FILTER (WHERE event_name='odds_changed') > 0 AS has_odds_change,
              count(*) FILTER (WHERE event_name='selection_removed') >= 2 AS repeated_removal,
              count(*) FILTER (WHERE event_name='deposit_failed') > 0 AS deposit_failure,
              count(*) FILTER (WHERE event_name='odds_changed') >= 2 AS multiple_price_changes,
              coalesce(max(time_in_betslip), 0.0) AS time_in_betslip,
              coalesce(max(time_in_betslip), 0.0) > 120 AS long_betslip
            FROM events GROUP BY session_id
        """)
        ctes = ["f0 AS (SELECT session_id FROM session_base)"]
        for i, step in enumerate(FUNNEL_STEPS, 1):
            prior = f"AND e.timestamp > p.step_{i-1}_at" if i > 1 else ""
            ctes.append(f"""f{i} AS (
                SELECT p.*, min(e.timestamp) AS step_{i}_at FROM f{i-1} p
                LEFT JOIN events e ON e.session_id=p.session_id
                  AND e.event_name='{step}' {prior}
                GROUP BY ALL)""")
        columns = ", ".join(f"f6.step_{i}_at" for i in range(1, 7))
        self.con.execute(f"CREATE TEMP TABLE session_facts AS WITH {','.join(ctes)} "
                         f"SELECT b.*, {columns} FROM session_base b "
                         "JOIN f6 USING(session_id)")

    @staticmethod
    def _bounds(period):
        periods = {"Pre-release": (PRE_START, PRE_END),
                   "Post-release": (POST_START, POST_END),
                   "Experiment": (EXPERIMENT_START, EXPERIMENT_END),
                   "All activity": (DATA_START, DATA_END)}
        if period not in periods:
            raise ValueError(f"Unknown period: {period}")
        return periods[period]

    def _filter_frame(self, frame, filters, anchor="session_start"):
        start, end = self._bounds(filters.period)
        mask = frame[anchor].ge(start) & frame[anchor].lt(end + pd.Timedelta(days=1))
        for attr, column in (("platforms", "platform"), ("segments", "player_segment"),
                             ("markets", "market"), ("channels", "acquisition_channel"),
                             ("statuses", "new_vs_returning"), ("versions", "app_version")):
            values = getattr(filters, attr)
            if values:
                mask &= frame[column].isin(values)
        return frame.loc[mask].copy()

    def filtered_sessions(self, filters=Filters()):
        return self._filter_frame(self.sessions, filters)

    @staticmethod
    def _rate(numerator, denominator):
        return float(numerator / denominator) if denominator else None

    def overview(self, filters=Filters()):
        frame = self.filtered_sessions(filters)
        betslips = int(frame.has_betslip.sum())
        bets = int((frame.has_betslip & frame.converted).sum())
        result = dict(active_players=int(frame.user_id.nunique()), sessions=len(frame),
                      bets=bets, betslip_sessions=betslips,
                      conversion=self._rate(bets, betslips),
                      abandonment=self._rate((frame.has_betslip & frame.abandoned).sum(), betslips))
        members = self._retention_members(filters, "acquisition")
        for day in (1, 7, 30):
            eligible = int(members[f"d{day}_eligible"].sum())
            result[f"d{day}_eligible"] = eligible
            result[f"d{day}"] = self._rate(members[f"d{day}_retained"].sum(), eligible)
        return result

    def _release_interval(self, pre, post, key):
        """Percentile bootstrap: the same sampled user weights both periods.

        This reflects repeated-user sampling variation, not release attribution;
        it does not account for common calendar shocks or unmeasured confounding.
        """
        full_key = (self._source_key, key)
        local_key = ("release_interval", key)
        if local_key in self._cache:
            return self._cache[local_key]
        if self._source_key:
            with _SESSION_CACHE_LOCK:
                cached = _RELEASE_CI_CACHE.get(full_key)
            if cached is not None:
                return cached
        a = pre[pre.has_betslip].groupby("user_id", observed=True).agg(a_bets=("converted", "sum"), a_n=("session_id", "size"))
        b = post[post.has_betslip].groupby("user_id", observed=True).agg(b_bets=("converted", "sum"), b_n=("session_id", "size"))
        values = a.join(b, how="outer").fillna(0).to_numpy(dtype=float)
        result = (None, None)
        if min(len(a), len(b)) >= 30:
            rng = np.random.default_rng(42)
            deltas = []
            for _ in range(20):  # 1,000 replicates, bounded temporary memory
                sampled = values[rng.integers(0, len(values), size=(50, len(values)))].sum(axis=1)
                ok = (sampled[:, 1] > 0) & (sampled[:, 3] > 0)
                deltas.extend((100 * (sampled[ok, 2] / sampled[ok, 3] - sampled[ok, 0] / sampled[ok, 1])).tolist())
            if deltas:
                result = tuple(float(x) for x in np.quantile(deltas, [.025, .975]))
        if self._source_key:
            with _SESSION_CACHE_LOCK:
                _RELEASE_CI_CACHE[full_key] = result
                while len(_RELEASE_CI_CACHE) > 64:
                    _RELEASE_CI_CACHE.popitem(last=False)
        self._cache[local_key] = result
        return result

    @staticmethod
    def _standardized_conversion(pre, post):
        """Hold platform weights at pre-period shares on common support."""
        a = pre[pre.has_betslip].groupby("platform", observed=True).converted.agg(["sum", "count"])
        b = post[post.has_betslip].groupby("platform", observed=True).converted.agg(["sum", "count"])
        joined = a.join(b, lsuffix="_pre", rsuffix="_post", how="inner")
        if joined.empty:
            return dict(standardized_pre_conversion=None, standardized_post_conversion=None,
                        standardized_delta_pp=None, standardization_coverage=0.0,
                        common_support_pre_share=0.0, common_support_post_share=0.0)
        weights = joined.count_pre / joined.count_pre.sum()
        pa = float((weights * joined.sum_pre / joined.count_pre).sum())
        pb = float((weights * joined.sum_post / joined.count_post).sum())
        ca = float(joined.count_pre.sum() / a["count"].sum())
        cb = float(joined.count_post.sum() / b["count"].sum())
        return dict(standardized_pre_conversion=pa, standardized_post_conversion=pb,
                    standardized_delta_pp=100 * (pb-pa), standardization_coverage=min(ca, cb),
                    common_support_pre_share=ca, common_support_post_share=cb)

    def release_comparison(self, filters=Filters(), with_uncertainty=False):
        pre = self.filtered_sessions(replace(filters, period="Pre-release"))
        post = self.filtered_sessions(replace(filters, period="Post-release"))
        records = []
        for group in ("All", "Mobile", "Desktop"):
            a = pre if group == "All" else pre[pre.device_group.eq(group)]
            b = post if group == "All" else post[post.device_group.eq(group)]
            na, nb = int(a.has_betslip.sum()), int(b.has_betslip.sum())
            pa = self._rate((a.converted & a.has_betslip).sum(), na)
            pb = self._rate((b.converted & b.has_betslip).sum(), nb)
            interval_key = (replace(filters, period="All activity"), group)
            low, high = self._release_interval(a, b, interval_key) if with_uncertainty else (None, None)
            records.append(dict(group=group, pre_sessions=len(a), post_sessions=len(b),
                                pre_betslip_sessions=na, post_betslip_sessions=nb,
                                pre_conversion=pa, post_conversion=pb,
                                delta_pp=100 * (pb - pa) if pa is not None and pb is not None else None,
                                ci_low_pp=low, ci_high_pp=high,
                                **self._standardized_conversion(a, b)))
        return pd.DataFrame(records)

    def segment_opportunities(self, dimension="player_segment", filters=Filters()):
        """Observed rate gap at post volume; not causal lost bets or revenue."""
        a = self.segments(dimension, replace(filters, period="Pre-release"))
        b = self.segments(dimension, replace(filters, period="Post-release"))
        joined = a[["segment", "betslip_sessions", "conversion"]].merge(
            b[["segment", "betslip_sessions", "conversion"]], on="segment", suffixes=("_pre", "_post"))
        joined = joined.rename(columns={"betslip_sessions_pre": "pre_betslip_sessions",
                                        "betslip_sessions_post": "post_betslip_sessions",
                                        "conversion_pre": "pre_conversion", "conversion_post": "post_conversion"})
        joined = joined[(joined.pre_betslip_sessions >= 100) & (joined.post_betslip_sessions >= 100)].copy()
        joined["delta_pp"] = 100 * (joined.post_conversion - joined.pre_conversion)
        joined["post_volume_conversion_gap"] = ((joined.pre_conversion - joined.post_conversion)
                                                 * joined.post_betslip_sessions).clip(lower=0)
        joined = joined.sort_values("post_volume_conversion_gap", ascending=False).reset_index(drop=True)
        joined["rank"] = np.arange(1, len(joined) + 1)
        return joined

    def daily_conversion(self, filters=Filters()):
        frame = self.filtered_sessions(filters)
        frame = frame[frame.has_betslip]
        if frame.empty:
            return pd.DataFrame(columns=["date", "device_group", "betslip_sessions", "bets", "conversion"])
        daily = frame.groupby(["session_date", "device_group"], observed=True).agg(
            betslip_sessions=("session_id", "size"), bets=("converted", "sum")).reset_index()
        daily["conversion"] = daily.bets / daily.betslip_sessions
        return daily.rename(columns={"session_date": "date"})

    def funnel(self, filters=Filters()):
        frame = self.filtered_sessions(filters)
        rows, previous, first, previous_sessions, first_sessions = [], None, None, None, None
        for i, step in enumerate(FUNNEL_STEPS, 1):
            eligible = frame[frame[f"step_{i}_at"].notna()]
            users = int(eligible.user_id.nunique())
            if i == 1:
                first = users
                first_sessions = len(eligible)
            user_step = self._rate(users, first if i == 1 else previous)
            session_step = self._rate(len(eligible), first_sessions if i == 1 else previous_sessions)
            rows.append(dict(step=step, users=users, sessions=len(eligible),
                             step_conversion=user_step, total_conversion=self._rate(users, first),
                             user_step_conversion=user_step, user_total_conversion=self._rate(users, first),
                             session_step_conversion=session_step,
                             session_total_conversion=self._rate(len(eligible), first_sessions)))
            previous = users
            previous_sessions = len(eligible)
        return pd.DataFrame(rows)

    def friction(self, filters=Filters()):
        frame = self.filtered_sessions(filters)
        # Conflicting terminal states are excluded from association comparisons.
        abandoned = frame[frame.has_betslip & frame.abandoned & ~frame.converted]
        completed = frame[frame.has_betslip & frame.converted & ~frame.abandoned]
        rows = []
        for field, label in (("has_odds_change", "Odds changed"),
                             ("repeated_removal", "Repeated selection removal (2+)"),
                             ("long_betslip", "Long betslip duration (>120s)"),
                             ("deposit_failure", "Deposit failure"),
                             ("multiple_price_changes", "Multiple price changes (2+)")):
            ac, cc = int(abandoned[field].sum()), int(completed[field].sum())
            ar, cr = self._rate(ac, len(abandoned)), self._rate(cc, len(completed))
            rows.append(dict(behavior=label, abandoned_with=ac, abandoned_total=len(abandoned),
                             completed_with=cc, completed_total=len(completed),
                             abandoned_rate=ar, completed_rate=cr,
                             difference_pp=100 * (ar - cr) if ar is not None and cr is not None else None,
                             ratio=ar / cr if ar is not None and cr else None))
        return pd.DataFrame(rows).sort_values("difference_pp", ascending=False, na_position="last").reset_index(drop=True)

    def friction_comparison(self, filters=Filters()):
        """Behavior-prevalence association, before/after, within device group.

        Neither odds exposure nor dwell is randomized. Longer sessions have more
        opportunity for price changes; terminal duration can be a consequence of
        abandonment. These comparisons support investigation, not causal ranking.
        """
        records = []
        for group, platforms in (("Mobile", ("Android", "iOS", "Mobile Web")),
                                 ("Desktop", ("Desktop Web",))):
            chosen = tuple(p for p in platforms if not filters.platforms or p in filters.platforms)
            if not chosen:
                continue
            pre = self.friction(replace(filters, period="Pre-release", platforms=chosen)).set_index("behavior")
            post = self.friction(replace(filters, period="Post-release", platforms=chosen)).set_index("behavior")
            for behavior in pre.index:
                row = {"group": group, "behavior": behavior,
                       "outcome_adjacent": behavior.startswith("Long betslip")}
                for period, source in (("pre", pre.loc[behavior]), ("post", post.loc[behavior])):
                    for metric in ("abandoned_rate", "completed_rate", "difference_pp", "abandoned_total", "completed_total"):
                        row[f"{period}_{metric}"] = source[metric]
                row["change_in_difference_pp"] = (row["post_difference_pp"] - row["pre_difference_pp"]
                                                  if pd.notna(row["post_difference_pp"]) and pd.notna(row["pre_difference_pp"]) else None)
                records.append(row)
        columns = ["group", "behavior", "outcome_adjacent", "pre_abandoned_rate", "pre_completed_rate",
                   "pre_difference_pp", "pre_abandoned_total", "pre_completed_total", "post_abandoned_rate",
                   "post_completed_rate", "post_difference_pp", "post_abandoned_total", "post_completed_total",
                   "change_in_difference_pp"]
        return pd.DataFrame(records, columns=columns)

    def _retention_members(self, filters, cohort_type, followup_end=None):
        """Acquisition: registered acquisition. Activity: first selected session.

        Membership dimensions are frozen at the anchor. Retention is an exact
        calendar-day return in any recorded session, regardless of later platform
        or selected period. Each horizon has a separate observable denominator.
        """
        cutoff = pd.Timestamp(followup_end).normalize() if followup_end is not None else None
        coverage_end = (min(self.observation_end, cutoff) if cutoff is not None and self.observation_end is not None
                        else self.observation_end)
        cache_key = ("retention", filters, cohort_type, cutoff)
        if cache_key in self._cache:
            return self._cache[cache_key]
        if cohort_type == "acquisition":
            members = self._filter_frame(self._acquisition_sessions, filters)
        elif cohort_type == "activity":
            members = (self.filtered_sessions(filters).sort_values(["session_start", "session_id"])
                       .drop_duplicates("user_id"))
        else:
            raise ValueError("cohort_type must be 'acquisition' or 'activity'")
        members = members.copy()
        anchor = members.session_date
        members["cohort"] = anchor - pd.to_timedelta(anchor.dt.dayofweek, unit="D")
        members["release_era"] = np.where(anchor.lt(RELEASE_DATE), "Pre-release", "Post-release")
        for day in (1, 7, 30):
            target = anchor + pd.Timedelta(days=day)
            eligible = (target.le(coverage_end) & anchor.ge(self.observation_start)
                        if coverage_end is not None else pd.Series(False, index=members.index))
            members[f"d{day}_eligible"] = eligible
            lookup = pd.MultiIndex.from_arrays([members.user_id, target])
            members[f"d{day}_retained"] = lookup.isin(self._activity_days) & eligible
        self._cache[cache_key] = members
        return members

    def retention(self, filters=Filters(), cohort_type="acquisition", *, followup_end=None):
        """Weekly cohorts, exact-day N return; see _retention_members for anchors."""
        members = self._retention_members(filters, cohort_type, followup_end=followup_end)
        columns = ["cohort", "release_era", "anchor_start", "anchor_end", "cohort_size",
                   "d1", "d7", "d30", "d1_eligible", "d7_eligible", "d30_eligible",
                   "d1_retained", "d7_retained", "d30_retained"]
        records = []
        for (cohort, era), group in members.groupby(["cohort", "release_era"], sort=True):
            row = dict(cohort=cohort, release_era=era, cohort_size=len(group),
                       anchor_start=group.session_date.min(), anchor_end=group.session_date.max())
            for day in (1, 7, 30):
                eligible = int(group[f"d{day}_eligible"].sum())
                row[f"d{day}_eligible"] = eligible
                row[f"d{day}_retained"] = int(group[f"d{day}_retained"].sum())
                row[f"d{day}"] = self._rate(row[f"d{day}_retained"], eligible)
            records.append(row)
        return (pd.DataFrame(records, columns=columns)
                .sort_values(["anchor_start", "anchor_end"], kind="stable")
                .reset_index(drop=True))

    def retention_trend(self, filters=Filters(), cohort_type="acquisition"):
        return self.retention(filters, cohort_type)

    def retention_curve(self, filters=Filters(), cohort_type="acquisition", horizons=range(1, 31)):
        members = self._retention_members(filters, cohort_type)
        rows = []
        for day in horizons:
            if not isinstance(day, int) or day < 1:
                raise ValueError("Retention horizons must be positive integer days.")
            target = members.session_date + pd.Timedelta(days=day)
            eligible = (target.le(self.observation_end) & members.session_date.ge(self.observation_start)
                        if self.observation_end is not None else pd.Series(False, index=members.index))
            lookup = pd.MultiIndex.from_arrays([members.user_id, target])
            retained = int((lookup.isin(self._activity_days) & eligible).sum())
            count = int(eligible.sum())
            rows.append(dict(day=day, retained=retained, eligible=count,
                             retention=self._rate(retained, count), cohort_size=len(members)))
        return pd.DataFrame(rows, columns=["day", "retained", "eligible", "retention", "cohort_size"])

    def segments(self, dimension, filters=Filters(), cohort_type="activity"):
        if dimension not in DIMENSIONS:
            raise ValueError(f"Unsupported dimension: {dimension}")
        frame = self.filtered_sessions(filters)
        members = self._retention_members(filters, cohort_type)
        columns = ["segment", "users", "sessions", "betslip_sessions", "bets", "conversion",
                   "sessions_per_user", "bets_per_user", "abandonment", "d7", "d7_eligible",
                   "cohort_users", "retention_basis"]
        rows = []
        for label, group in frame.groupby(dimension, dropna=False, observed=True):
            users = int(group.user_id.nunique())
            betslips = int(group.has_betslip.sum())
            bets = int((group.has_betslip & group.converted).sum())
            eligible = members[members[dimension].eq(label)]
            denom = int(eligible.d7_eligible.sum())
            rows.append(dict(segment=label, users=users, sessions=len(group), betslip_sessions=betslips,
                             bets=bets, conversion=self._rate(bets, betslips),
                             sessions_per_user=self._rate(len(group), users), bets_per_user=self._rate(bets, users),
                             abandonment=self._rate((group.has_betslip & group.abandoned).sum(), betslips),
                             d7=self._rate(eligible.d7_retained.sum(), denom), d7_eligible=denom,
                             cohort_users=len(eligible), retention_basis=cohort_type))
        return pd.DataFrame(rows, columns=columns)

    def experiment(self, filters=Filters(), dimension=None):
        from scipy.stats import binomtest, chi2
        dimension = dimension or "device_group"
        if dimension not in ("device_group", "platform", "new_vs_returning", "player_segment"):
            raise ValueError("Unsupported experiment breakdown.")
        # First exposure is selected BEFORE user-facing filters. Selecting a later
        # matching exposure would condition on repeat behavior after treatment.
        exposure_sessions = self.sessions.assign(exposure_at=self.sessions.betslip_opened_at)
        all_exposures = self._filter_frame(exposure_sessions, Filters(period="Experiment"), anchor="exposure_at")
        all_exposures = all_exposures[all_exposures.has_betslip & all_exposures.experiment_variant.isin(["A", "B"])]
        first = (all_exposures.sort_values(["exposure_at", "session_id"])
                 .drop_duplicates("user_id"))
        first = first.assign(exposure_date=first.exposure_at.dt.normalize())
        all_first = first
        first = self._filter_frame(first, replace(filters, period="Experiment"), anchor="exposure_at")

        def summarize(frame, outcome="converted"):
            rows = []
            for variant in ("A", "B"):
                arm = frame[frame.experiment_variant.eq(variant)]
                n, successes = len(arm), int(arm[outcome].sum())
                low, high = _wilson(successes, n)
                rows.append(dict(variant=variant, users=n, conversions=successes,
                                 conversion=self._rate(successes, n), ci_low=low, ci_high=high))
            return rows

        def effect_of(rows):
            a, b = rows
            return compare_proportions(a["conversions"], a["users"], b["conversions"], b["users"])

        def srm(frame):
            n = len(frame)
            return float(binomtest(int(frame.experiment_variant.eq("A").sum()), n, p=.5).pvalue) if n else None

        summary = summarize(first)
        a, b = summary
        effect = effect_of(summary)
        family, interactions, balance = [], [], []
        # This fixed family includes every supported subgroup view. Toggling the
        # breakdown cannot conveniently shrink the multiple-testing correction.
        for dim in ("device_group", "platform", "new_vs_returning", "player_segment"):
            subgroup_rows = []
            for label, group in first.groupby(dim, dropna=False, observed=True):
                arm_rows = summarize(group)
                ga, gb = arm_rows
                test = effect_of(arm_rows)
                row = dict(dimension=dim, segment=label, a_users=ga["users"], b_users=gb["users"],
                           a_conversion=ga["conversion"], b_conversion=gb["conversion"],
                           delta_pp=test["absolute_uplift_pp"], p_value=test["p_value"],
                           ci_low_pp=test["ci_low_pp"], ci_high_pp=test["ci_high_pp"])
                family.append(row)
                subgroup_rows.append((row, test))
                balance.append(dict(dimension=dim, segment=label, a_users=ga["users"], b_users=gb["users"],
                                    assignment_difference_pp=(100 * (gb["users"] / b["users"] - ga["users"] / a["users"])
                                                              if a["users"] and b["users"] else None)))
            # A Wald omnibus for equality of absolute risk differences. Disjoint
            # user strata give independent contrasts; sparse cells make this
            # approximation unsuitable, so it is withheld rather than forced.
            estimable = len(subgroup_rows) >= 2 and all(not t["low_expected_counts"] and t["p_value"] is not None for _, t in subgroup_rows)
            statistic, interaction_p, df = None, None, None
            if estimable:
                differences = np.array([r["delta_pp"] / 100 for r, _ in subgroup_rows])
                variances = np.array([r["a_conversion"] * (1-r["a_conversion"]) / r["a_users"]
                                      + r["b_conversion"] * (1-r["b_conversion"]) / r["b_users"] for r, _ in subgroup_rows])
                if (variances > 0).all():
                    weights = 1 / variances
                    average = np.sum(weights * differences) / weights.sum()
                    statistic = float(np.sum(weights * (differences-average) ** 2))
                    df = len(subgroup_rows) - 1
                    interaction_p = float(chi2.sf(statistic, df))
            interactions.append(dict(dimension=dim, statistic=statistic, df=df, p_value=interaction_p,
                                     method="Wald omnibus: equal absolute risk differences across disjoint user strata"))
        for row, adjusted in zip(family, _holm([r["p_value"] for r in family])):
            row["p_adjusted"] = adjusted
        for row, adjusted in zip(interactions, _holm([r["p_value"] for r in interactions])):
            row["p_adjusted"] = adjusted
        heterogeneity = pd.DataFrame([r for r in family if r["dimension"] == dimension],
                                    columns=["dimension", "segment", "a_users", "b_users", "a_conversion", "b_conversion",
                                             "delta_pp", "ci_low_pp", "ci_high_pp", "p_value", "p_adjusted"])
        interaction = next(row for row in interactions if row["dimension"] == dimension)
        # A secondary per-user D7 guardrail, anchored to the same first exposure.
        target = first.exposure_date + pd.Timedelta(days=7)
        mature = (target.le(self.observation_end) & first.exposure_date.ge(self.observation_start)
                  if self.observation_end is not None else pd.Series(False, index=first.index))
        guardrail_frame = first.loc[mature].copy()
        lookup = pd.MultiIndex.from_arrays([guardrail_frame.user_id, target.loc[mature]])
        guardrail_frame["d7_returned"] = lookup.isin(self._activity_days)
        guardrail_summary = summarize(guardrail_frame, "d7_returned")
        guardrail_effect = effect_of(guardrail_summary)
        margin = -2.0
        guardrail_status = ("No eligible evidence" if guardrail_effect["ci_low_pp"] is None else
                            "Margin cleared" if guardrail_effect["ci_low_pp"] > margin else
                            "Material decline indicated" if guardrail_effect["ci_high_pp"] < margin else "Inconclusive")
        return dict(summary=pd.DataFrame(summary), effect=effect,
                    heterogeneity=heterogeneity, interaction=interaction,
                    guardrail=dict(summary=pd.DataFrame(guardrail_summary), effect=guardrail_effect,
                                   margin_pp=margin, status=guardrail_status,
                                   eligible_users=len(guardrail_frame), exposed_users=len(first),
                                   definition="Exact-day D7 activity after first experiment exposure; any platform. Each arm denominator includes only users with declared complete seven-day follow-up."),
                    planning=dict(practical_uplift_pp=2.0, d7_margin_pp=margin,
                                  policy="Illustrative retrospective decision policy: require conversion lower 95% bound above +2 pp and D7 lower bound above −2 pp. These thresholds were not preregistered; no post-hoc power or causal rollout claim."),
                    exposure_balance=pd.DataFrame(balance, columns=["dimension", "segment", "a_users", "b_users", "assignment_difference_pp"]),
                    srm_p_value=srm(first), overall_srm_p_value=srm(all_first),
                    selection_warning="First-exposure attributes are frozen before the outcome, but app/version/status filters and repeated analyst exploration can select populations. Randomization identifies only the exposed eligible population; use the unfiltered primary result and allocation check as the reference.",
                    explanation="One binary outcome per user at their first experiment betslip exposure; "
                    "conversion must occur in that session. Filters use first-exposure attributes. "
                    "95% arm intervals: Wilson; B−A interval: Newcombe; two-sided pooled z test "
                    "(Fisher exact if any expected cell is below 5). "
                    "Subgroup p-values use Holm across every supported subgroup contrast in this filtered view; "
                    "omnibus interaction p-values use Holm across the four dimensions. Subgroup CIs are pointwise; "
                    "filter exploration remains exploratory. The omnibus tests equal absolute effects, not a difference in significance. "
                    "SRM is an exact two-sided binomial test of expected 50:50 exposure allocation.")

    def journey_sessions(self, filters=Filters(), limit=None):
        frame = self.filtered_sessions(filters)
        ordered = frame.sort_values("session_start", ascending=False)
        return ordered if limit is None else ordered.head(max(0, int(limit)))

    def journey(self, session_id):
        result = self.con.execute("SELECT * FROM events WHERE session_id=? ORDER BY timestamp,event_id",
                                  [str(session_id)]).df()
        result["seconds_since_previous"] = result.timestamp.diff().dt.total_seconds().fillna(0)
        return result

    def findings(self, filters=Filters()):
        """Numerically derived observations; pre/post always uses matched 28 days."""
        comparison = self.release_comparison(filters).set_index("group")
        all_row = comparison.loc["All"]
        if min(all_row.pre_betslip_sessions, all_row.post_betslip_sessions) < 30:
            return [dict(title="Release comparison has limited data", kind="neutral",
                         detail="At least 30 betslip sessions in each release window are needed for headline observations.",
                         evidence=f"Pre: {int(all_row.pre_betslip_sessions):,}; post: {int(all_row.post_betslip_sessions):,} betslip sessions.")]
        rows = []
        for group in ("All", "Mobile", "Desktop"):
            row = comparison.loc[group]
            if min(row.pre_betslip_sessions, row.post_betslip_sessions) < 30:
                continue
            delta = row.delta_pp
            movement = "fell" if delta < 0 else "rose"
            rows.append(dict(title=f"{group if group != 'All' else 'Overall'} conversion {movement} {abs(delta):.1f} pp",
                             detail=f"Betslip-to-bet conversion moved from {row.pre_conversion:.1%} to {row.post_conversion:.1%} across matched 28-day release windows.",
                             evidence=f"Pre n={int(row.pre_betslip_sessions):,}; post n={int(row.post_betslip_sessions):,}. Observational comparison.",
                             kind="risk" if delta < -2 else "opportunity" if delta > 2 else "neutral"))
        # Combine the platform comparison to make room for the affected-player
        # question, without picking a segment from a hard-coded story.
        platform_rows = [row for row in rows if row["title"].startswith(("Mobile", "Desktop"))]
        if len(platform_rows) == 2:
            mobile, desktop = comparison.loc["Mobile"], comparison.loc["Desktop"]
            rows = [rows[0], dict(
                title=f"Mobile changed {mobile.delta_pp:+.1f} pp; desktop {desktop.delta_pp:+.1f} pp",
                detail=f"Mobile conversion: {mobile.pre_conversion:.1%} to {mobile.post_conversion:.1%}. "
                       f"Desktop: {desktop.pre_conversion:.1%} to {desktop.post_conversion:.1%}.",
                evidence=f"Mobile pre/post n={int(mobile.pre_betslip_sessions):,}/{int(mobile.post_betslip_sessions):,}; "
                         f"desktop n={int(desktop.pre_betslip_sessions):,}/{int(desktop.post_betslip_sessions):,}.",
                kind="risk" if mobile.delta_pp < -2 else "neutral")]
        opportunities = self.segment_opportunities("player_segment", filters)
        if not opportunities.empty and opportunities.iloc[0].post_volume_conversion_gap > 0:
            worst = opportunities.iloc[0]
            rows.append(dict(title=f"{worst.segment}: largest observed gap at post-release volume",
                             detail=f"Conversion changed {worst.delta_pp:+.1f} pp across {int(worst.post_betslip_sessions):,} post-release betslips. "
                                    "Priority weights the observed rate gap by post-release volume.",
                             evidence=f"Pre/post n={int(worst.pre_betslip_sessions):,}/{int(worst.post_betslip_sessions):,}. "
                                      "Descriptive prioritization only: this is not causal lost bets or revenue, and platform/player mix can contribute.",
                             kind="risk" if worst.delta_pp < -2 else "neutral"))
        post_filter = replace(filters, period="Post-release")
        friction = self.friction_comparison(filters)
        valid = friction[(friction.behavior.eq("Odds changed")) &
                         (friction.pre_abandoned_total >= 30) & (friction.pre_completed_total >= 30) &
                         (friction.post_abandoned_total >= 30) & (friction.post_completed_total >= 30)].dropna(subset=["change_in_difference_pp"])
        if not valid.empty:
            row = valid.iloc[0]
            rows.append(dict(title=f"{row.group} odds-change prevalence gap changed {row.change_in_difference_pp:+.1f} pp",
                             detail=f"The abandoned-minus-completed odds-change prevalence gap moved from {row.pre_difference_pp:.1f} to {row.post_difference_pp:.1f} pp. "
                                    f"Post-release prevalence: {row.post_abandoned_rate:.1%} abandoned versus {row.post_completed_rate:.1%} completed.",
                             evidence=f"Post abandoned/completed n={int(row.post_abandoned_total):,}/{int(row.post_completed_total):,}. "
                                      "Exposure duration and other behaviors can confound this association; no causal ranking is implied.",
                             kind="risk" if row.change_in_difference_pp > 5 else "neutral"))
        pre_m = self._retention_members(replace(filters, period="Pre-release"), "acquisition")
        post_m = self._retention_members(post_filter, "acquisition")
        na, nb = int(pre_m.d7_eligible.sum()), int(post_m.d7_eligible.sum())
        if min(na, nb) >= 30:
            pa, pb = pre_m.d7_retained.sum() / na, post_m.d7_retained.sum() / nb
            rows.append(dict(title=f"Acquisition D7 retention changed {(pb-pa)*100:+.1f} pp",
                             detail=f"Exact-day D7 return moved from {pa:.1%} to {pb:.1%} for users acquired in the pre/post windows.",
                             evidence=f"Eligible acquired users: pre n={na:,}; post n={nb:,}. Later returns use the full observation window.",
                             kind="risk" if (pb-pa)*100 < -2 else "neutral"))
        return rows[:5]

    def quality(self):
        """Validate RAW events; deduplication cannot hide ingestion defects here."""
        if "quality" in self._cache:
            return self._cache["quality"].copy()
        records = []
        n = int(self.con.execute("SELECT count(*) FROM raw_events").fetchone()[0])
        ns = int(self.con.execute("SELECT count(*) FROM (SELECT session_id FROM raw_events GROUP BY session_id)").fetchone()[0])

        def check(name, query, detail, checked=n, params=None):
            failures = int(self.con.execute(query, params or []).fetchone()[0])
            records.append(dict(check=name, failures=failures, checked=int(checked),
                                status="FAIL" if failures else "PASS", detail=detail))

        check("Dataset has observations", "SELECT CASE WHEN (SELECT count(*) FROM raw_events)=0 OR (SELECT count(*) FROM raw_users)=0 THEN 1 ELSE 0 END",
              "An empty source cannot provide evidence of healthy instrumentation or product behavior.", 1)

        check("Missing event/user/session IDs", """SELECT count(*) FROM raw_events
            WHERE event_id IS NULL OR user_id IS NULL OR session_id IS NULL
               OR trim(CAST(user_id AS VARCHAR))='' OR trim(CAST(session_id AS VARCHAR))=''
               OR trim(CAST(event_id AS VARCHAR))=''""", "All events need stable identifiers.")
        check("Duplicate event IDs", "SELECT count(*)-count(DISTINCT event_id) FROM raw_events WHERE event_id IS NOT NULL",
              "Duplicate IDs are excluded from metrics but reported here.")
        check("Missing user dimension IDs", "SELECT count(*) FROM raw_users WHERE user_id IS NULL OR trim(CAST(user_id AS VARCHAR))=''",
              "The user table must identify every player.", len(self.users))
        check("Duplicate user IDs", "SELECT count(*)-count(DISTINCT user_id) FROM raw_users WHERE user_id IS NOT NULL",
              "User dimension must contain one row per user.", len(self.users))
        check("Unknown users", """SELECT count(*) FROM raw_events e
              WHERE e.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM raw_users u WHERE u.user_id=e.user_id)""",
              "Every event user must exist in the user table.")
        check("Missing or out-of-range timestamps", """SELECT count(*) FROM raw_events
            WHERE timestamp IS NULL OR timestamp < ? OR timestamp >= ?""",
              "Naive UTC timestamps must fall inside the declared observation interval.",
              params=[DATA_START, DATA_END + pd.Timedelta(days=1)])
        check("Unknown app versions", "SELECT count(*) FROM raw_events WHERE app_version IS NULL OR app_version NOT IN (SELECT unnest(?))",
              "Version must be in the tracking schema.", params=[list(APP_VERSIONS)])
        check("Unknown event names", "SELECT count(*) FROM raw_events WHERE event_name IS NULL OR event_name NOT IN (SELECT unnest(?))",
              "Only defined tracking-plan events are accepted.", params=[list(EVENT_NAMES)])
        check("Missing session context", """SELECT count(*) FROM raw_events WHERE
              platform IS NULL OR market IS NULL OR acquisition_channel IS NULL
              OR new_vs_returning IS NULL OR player_segment IS NULL OR device IS NULL
              OR (event_name IN ('sport_selected','event_opened','market_selected','selection_added',
                  'betslip_opened','odds_changed','selection_removed','bet_placement_started','bet_placed','betslip_abandoned')
                  AND (sport IS NULL OR sportsbook_category IS NULL))""",
              "Identity/session dimensions are required throughout; sports context is required only after sport selection.")
        check("Invalid platform or player status", """SELECT count(*) FROM raw_events
              WHERE platform NOT IN ('Android','iOS','Desktop Web','Mobile Web')
                 OR new_vs_returning NOT IN ('new','returning')""",
              "Platform and player status use the specified enums.")
        check("Missing or invalid bet parameters", """SELECT count(*) FROM raw_events WHERE
              (event_name='bet_placed' AND (stake IS NULL OR stake<=0 OR NOT isfinite(stake)))
              OR (event_name IN ('selection_added','betslip_opened','selection_removed','bet_placement_started','bet_placed','betslip_abandoned')
                  AND (selections_count IS NULL OR selections_count<0 OR selections_count != floor(selections_count)
                       OR bet_type IS NULL))
              OR (event_name IN ('betslip_opened','bet_placed','bet_placement_started') AND selections_count<1)
              OR (event_name IN ('bet_placed','betslip_abandoned')
                  AND (time_in_betslip IS NULL OR time_in_betslip<0 OR NOT isfinite(time_in_betslip)))""",
              "Successful bets need positive stake; betslip actions need selection/type parameters; terminal outcomes need nonnegative duration.")
        check("Missing or invalid odds parameters", """SELECT count(*) FROM raw_events
              WHERE event_name='odds_changed' AND
              (old_odds IS NULL OR new_odds IS NULL OR old_odds<=1 OR new_odds<=1
               OR NOT isfinite(old_odds) OR NOT isfinite(new_odds) OR old_odds=new_odds)""",
              "Price updates need distinct finite decimal prices above 1.")
        check("Bet type matches selection count", """SELECT count(*) FROM raw_events
              WHERE selections_count IS NOT NULL AND
              ((selections_count=1 AND (bet_type IS NULL OR bet_type!='single'))
               OR (selections_count>1 AND (bet_type IS NULL OR bet_type!='accumulator')))""",
              "Single bets have one selection; accumulators have more than one.")
        check("Selection count reconciliation", """SELECT count(*) FROM (
              SELECT *, sum(CASE WHEN event_name='selection_added' THEN 1
                                 WHEN event_name='selection_removed' THEN -1 ELSE 0 END)
                        OVER (PARTITION BY session_id ORDER BY timestamp,event_id ROWS UNBOUNDED PRECEDING) AS actual_count
              FROM raw_events) e WHERE
              (event_name IN ('selection_added','selection_removed','betslip_opened','bet_placement_started','bet_placed','betslip_abandoned')
               AND (selections_count IS NULL OR selections_count!=actual_count)) OR actual_count<0""",
              "Each selection_added adds one; each removal subtracts one. Recorded counts must reconcile at every betslip action.")
        check("Deposit attempt sequencing", """SELECT count(*) FROM (
              SELECT *, lag(event_name) OVER (PARTITION BY session_id ORDER BY timestamp,event_id) AS previous_attempt_event,
                        lead(event_name) OVER (PARTITION BY session_id ORDER BY timestamp,event_id) AS next_attempt_event
              FROM raw_events WHERE event_name IN ('deposit_started','deposit_completed','deposit_failed')) e
              WHERE (event_name='deposit_started' AND
                     (next_attempt_event IS NULL OR next_attempt_event NOT IN ('deposit_completed','deposit_failed')))
                 OR (event_name IN ('deposit_completed','deposit_failed') AND
                     (previous_attempt_event IS NULL OR previous_attempt_event!='deposit_started'))""",
              "Serialized deposit attempts each have one start followed by exactly one success/failure.")
        check("Failed deposit recovered before bet", """SELECT count(*) FROM raw_events b
              WHERE b.event_name='bet_placed' AND EXISTS (
                SELECT 1 FROM raw_events f WHERE f.session_id=b.session_id AND f.event_name='deposit_failed'
                 AND f.timestamp<b.timestamp AND NOT EXISTS (
                  SELECT 1 FROM raw_events r WHERE r.session_id=b.session_id AND r.event_name='deposit_completed'
                   AND r.timestamp>f.timestamp AND r.timestamp<b.timestamp))""",
              "This model assumes a failed deposit reflects insufficient funds: conversion requires a later successful recovery.")
        check("New-user bet has funding", """SELECT count(*) FROM raw_events b
              WHERE b.event_name='bet_placed' AND b.new_vs_returning='new' AND NOT EXISTS (
                SELECT 1 FROM raw_events d WHERE d.session_id=b.session_id AND d.event_name='deposit_completed'
                 AND d.timestamp<b.timestamp)""",
              "Newly registered users must successfully fund before their first-session bet; returning users may have an existing balance.")
        self.con.execute("""CREATE OR REPLACE TEMP VIEW raw_session_quality AS
            SELECT session_id,
              count(DISTINCT user_id) AS users, count(DISTINCT platform) AS platforms,
              count(DISTINCT app_version) AS versions, count(DISTINCT experiment_variant) AS variants,
              count(*) FILTER (WHERE event_name='session_ended') AS ends,
              count(*) FILTER (WHERE event_name='betslip_opened') AS opens,
              count(*) FILTER (WHERE event_name='bet_placed') AS bets,
              count(*) FILTER (WHERE event_name='betslip_abandoned') AS abandons,
              min(timestamp) FILTER (WHERE event_name='betslip_opened') AS opened_at,
              min(timestamp) FILTER (WHERE event_name='session_ended') AS ended_at,
              min(timestamp) FILTER (WHERE event_name IN ('bet_placed','betslip_abandoned')) AS outcome_at,
              min(timestamp) AS first_at, max(timestamp) AS last_at
            FROM raw_events GROUP BY session_id""")
        check("Consistent session identity", "SELECT count(*) FROM raw_session_quality WHERE users!=1 OR platforms!=1 OR versions!=1 OR variants!=1",
              "User, platform, app version, and assigned exposure must stay fixed inside a session.", ns)
        check("Terminal and betslip cardinality", """SELECT count(*) FROM raw_session_quality
              WHERE ends!=1 OR opens>1 OR bets>1 OR abandons>1
                 OR (opens=1 AND bets+abandons!=1) OR (opens=0 AND bets+abandons>0)""",
              "Exactly one session end; every betslip has exactly one conversion or abandonment.", ns)
        check("Session ends last", "SELECT count(*) FROM raw_session_quality WHERE ended_at IS NOT NULL AND ended_at != last_at",
              "No behavior event may occur after session_ended.", ns)
        check("Outcome after betslip and before session end", """SELECT count(*) FROM raw_session_quality
              WHERE outcome_at IS NOT NULL AND (opened_at IS NULL OR outcome_at<=opened_at
                    OR ended_at IS NULL OR outcome_at>=ended_at)""",
              "Terminal betslip outcomes follow the opening and precede exit.", ns)
        check("Betslip duration matches timestamps", """SELECT count(*) FROM raw_events e JOIN raw_session_quality s USING(session_id)
              WHERE e.event_name IN ('bet_placed','betslip_abandoned') AND
              (s.opened_at IS NULL OR e.time_in_betslip IS NULL
               OR abs(e.time_in_betslip-date_diff('microsecond',s.opened_at,e.timestamp)/1000000.0)>0.000001)""",
              "Terminal time_in_betslip must equal elapsed UTC time since the opening, not a separately simulated value.")
        check("Odds changes inside open betslip", """SELECT count(*) FROM raw_events e
              JOIN raw_session_quality s USING(session_id) WHERE e.event_name='odds_changed'
              AND (s.opened_at IS NULL OR e.timestamp<=s.opened_at OR s.outcome_at IS NULL
                   OR e.timestamp>=s.outcome_at OR e.timestamp>=s.ended_at)""",
              "Price changes must happen after betslip opening and before its outcome.")
        # Every observed funnel event must have all ordered prerequisites; do not
        # mistake an early malformed repeat for a valid later progression.
        clauses = []
        for i, step in enumerate(FUNNEL_STEPS[1:], 2):
            clauses.append(f"(e.event_name='{step}' AND (s.step_{i-1}_at IS NULL OR e.timestamp<=s.step_{i-1}_at))")
        check("Ordered funnel prerequisites", "SELECT count(*) FROM raw_events e JOIN session_facts s USING(session_id) WHERE " + " OR ".join(clauses),
              "Each downstream funnel event needs prior steps in the same session, with strictly increasing timestamps.")
        check("Removal inside open betslip", """SELECT count(*) FROM raw_events e JOIN raw_session_quality s USING(session_id)
              WHERE e.event_name='selection_removed' AND (s.opened_at IS NULL OR e.timestamp<=s.opened_at
                OR s.outcome_at IS NULL OR e.timestamp>=s.outcome_at)""",
              "Selection removal occurs within an active betslip.")
        check("Experiment exposure eligibility", """SELECT count(*) FROM raw_events e JOIN raw_session_quality s USING(session_id)
              WHERE e.experiment_variant IS NULL OR e.experiment_variant NOT IN ('A','B','not enrolled')
                 OR (e.experiment_variant IN ('A','B') AND
                    (s.opens=0 OR s.opened_at < ? OR s.opened_at >= ?))""",
              "A/B labels are restricted to betslip-exposed sessions in the experiment window.",
              params=[EXPERIMENT_START, EXPERIMENT_END + pd.Timedelta(days=1)])
        check("Missing experiment exposure labels", """SELECT count(*) FROM raw_events e JOIN raw_session_quality s USING(session_id)
              WHERE s.opens=1 AND s.opened_at>=? AND s.opened_at<? AND e.experiment_variant='not enrolled'""",
              "Eligible betslip sessions must receive the frozen A/B exposure label.",
              params=[EXPERIMENT_START, EXPERIMENT_END + pd.Timedelta(days=1)])
        check("Stable randomized assignment", """SELECT count(*) FROM
              (SELECT user_id FROM raw_events WHERE experiment_variant IN ('A','B')
               GROUP BY user_id HAVING count(DISTINCT experiment_variant)>1)""",
              "A user cannot cross between A and B after assignment.", len(self.users))
        check("Exposure agrees with user assignment", """SELECT count(*) FROM raw_events e
              JOIN raw_users u USING(user_id) WHERE e.experiment_variant IN ('A','B')
              AND (u.experiment_variant IS NULL OR e.experiment_variant!=u.experiment_variant)""",
              "Exposed events must agree with the preassigned user variant.")
        check("Acquisition matches first observed activity", """SELECT count(*) FROM raw_users u
              LEFT JOIN (SELECT user_id,min(timestamp) first_at FROM raw_events GROUP BY user_id) e USING(user_id)
              WHERE u.acquired_at IS NULL OR (u.acquired_at>=? AND u.acquired_at<?
                    AND (e.first_at IS NULL OR u.acquired_at!=e.first_at))
                 OR e.first_at<u.acquired_at""",
              "Registrations inside declared complete capture require an observed anchor; pre-existing users may be left-truncated but events cannot predate acquisition.", len(self.users),
              params=[self.observation_start, (self.observation_end + pd.Timedelta(days=1)) if self.observation_end is not None else self.observation_start])
        check("Acquisition registration order", """SELECT count(*) FROM raw_users u
              WHERE u.acquired_at>=? AND u.acquired_at<? AND (
                NOT EXISTS (SELECT 1 FROM raw_events e WHERE e.user_id=u.user_id AND e.event_name='registration_started' AND e.timestamp=u.acquired_at)
                OR NOT EXISTS (SELECT 1 FROM raw_events s JOIN raw_events c ON s.session_id=c.session_id
                  WHERE s.user_id=u.user_id AND s.event_name='registration_started' AND s.timestamp=u.acquired_at
                    AND c.event_name='registration_completed' AND c.timestamp>s.timestamp))""",
              "A recorded acquisition starts registration and completes it later in the same session.", len(self.users),
              params=[self.observation_start, (self.observation_end + pd.Timedelta(days=1)) if self.observation_end is not None else self.observation_start])
        result = pd.DataFrame(records)
        self._cache["quality"] = result
        return result.copy()

    def close(self):
        self.con.close()
