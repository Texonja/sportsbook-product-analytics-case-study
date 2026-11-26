"""Small hand-built fixtures target mistakes hidden by large plausible charts."""
import numpy as np
import pandas as pd
import pytest

from sportsbook_lab.analytics import Analytics, Filters, FUNNEL_STEPS, compare_proportions, _holm
from sportsbook_lab.config import DATA_START, DATA_END, EXPERIMENT_START, PRE_START, POST_START, RELEASE_DATE


def session(user, sid, date, steps=None, *, platform="Android", status="new",
            variant="not enrolled", version="1.8.0", segment="casual"):
    steps = list(steps if steps is not None else FUNNEL_STEPS)
    prefix = ["registration_started", "registration_completed"] if status == "new" else ["login"]
    if status == "new" and "bet_placed" in steps:
        prefix += ["deposit_started", "deposit_completed"]
    names = prefix + ["sportsbook_opened", "sport_selected"] + steps + ["session_ended"]
    rows = []
    for i, name in enumerate(names):
        rows.append(dict(event_id=f"{sid}-{i}", user_id=user, session_id=sid,
                         timestamp=pd.Timestamp(date) + pd.Timedelta(seconds=i * 5),
                         event_name=name, platform=platform, market="UK",
                         acquisition_channel="organic", new_vs_returning=status,
                         player_segment=segment, experiment_variant=variant,
                         app_version=version, sport="Football", sportsbook_category="pre-match",
                         stake=10.0 if name == "bet_placed" else np.nan,
                         selections_count=1.0 if name in (*FUNNEL_STEPS[2:], "betslip_abandoned", "selection_removed") else np.nan,
                         old_odds=1.8 if name == "odds_changed" else np.nan,
                         new_odds=1.9 if name == "odds_changed" else np.nan,
                         device="handset" if platform != "Desktop Web" else "computer",
                         bet_type="single" if name in (*FUNNEL_STEPS[2:], "betslip_abandoned", "selection_removed") else None,
                         time_in_betslip=float((i - names.index("betslip_opened")) * 5)
                         if name in ("bet_placed", "betslip_abandoned") and "betslip_opened" in names else np.nan))
    return rows


def model(rows):
    events = pd.DataFrame(rows)
    first = events.sort_values("timestamp").drop_duplicates("user_id")
    users = first[["user_id", "platform", "market", "acquisition_channel", "player_segment"]].copy()
    users["acquired_at"] = first["timestamp"].values
    variant_map = events[events.experiment_variant.isin(["A", "B"])].drop_duplicates("user_id").set_index("user_id").experiment_variant
    users["experiment_variant"] = users.user_id.map(variant_map).fillna("A")
    return Analytics(users.reset_index(drop=True), events, observation_start=DATA_START, observation_end=DATA_END)


@pytest.fixture
def valid_model():
    rows = session("u1", "s1", PRE_START)
    rows += session("u2", "s2", PRE_START + pd.Timedelta(days=1),
                    list(FUNNEL_STEPS[:4]) + ["odds_changed", "betslip_abandoned"])
    result = model(rows)
    yield result
    result.close()


def test_valid_fixture_quality_passes(valid_model):
    checks = valid_model.quality()
    assert checks.status.eq("PASS").all(), checks[checks.status.eq("FAIL")].to_dict("records")


def test_funnel_is_ordered_in_one_session_and_deduplicates_events():
    rows = session("u1", "s1", PRE_START, list(FUNNEL_STEPS[:3]))
    # Same player later has a downstream-only malformed session. Its downstream
    # actions cannot be assembled with the first session into one valid funnel.
    rows += session("u1", "s2", PRE_START + pd.Timedelta(days=1), list(FUNNEL_STEPS[3:]), status="returning")
    rows += session("u2", "s3", PRE_START)
    rows.append(dict(rows[-2]))
    analytics = model(rows)
    try:
        funnel = analytics.funnel()
        assert funnel.users.tolist() == [2, 2, 2, 1, 1, 1]
        assert funnel.sessions.tolist() == [2, 2, 2, 1, 1, 1]
        assert funnel.total_conversion.iloc[-1] == .5
        assert analytics.overview()["bets"] == 2  # duplicated event cannot add a bet
        checks = analytics.quality().set_index("check")
        assert checks.loc["Duplicate event IDs", "failures"] == 1
        assert checks.loc["Ordered funnel prerequisites", "failures"] >= 1
    finally:
        analytics.close()


def test_repeated_early_step_does_not_block_later_valid_sequence():
    rows = session("u1", "s1", PRE_START, ["market_selected", *FUNNEL_STEPS])
    analytics = model(rows)
    try:
        assert analytics.funnel().users.tolist() == [1] * 6
        assert analytics.quality().set_index("check").loc["Ordered funnel prerequisites", "failures"] == 1
    finally:
        analytics.close()


def test_acquisition_membership_does_not_filter_future_return_platform():
    rows = session("u1", "s1", PRE_START, platform="Android")
    rows += session("u1", "s2", PRE_START + pd.Timedelta(days=7), platform="Desktop Web", status="returning")
    rows += session("u1", "s3", POST_START, status="returning")
    analytics = model(rows)
    try:
        f = Filters(period="Pre-release", platforms=("Android",))
        cohort = analytics.retention(f)
        assert cohort.d7_eligible.sum() == 1
        assert cohort.d7.iloc[0] == 1
        assert analytics.retention(Filters(period="Post-release")).empty
        activity = analytics.retention(Filters(period="Post-release"), "activity")
        assert activity.cohort_size.sum() == 1
        assert analytics.overview(f)["d7"] == 1
    finally:
        analytics.close()


def test_retention_is_exact_day_and_right_censors_each_denominator():
    rows = session("older", "o1", DATA_END - pd.Timedelta(days=10))
    rows += session("older", "o2", DATA_END - pd.Timedelta(days=2), status="returning")  # D8 is not D7
    rows += session("recent", "r1", DATA_END - pd.Timedelta(days=3))
    rows += session("recent", "r2", DATA_END - pd.Timedelta(days=2), status="returning")
    rows += session("last", "l1", DATA_END)
    analytics = model(rows)
    try:
        overview = analytics.overview()
        assert overview["d1_eligible"] == 2
        assert overview["d1"] == .5
        assert overview["d7_eligible"] == 1
        assert overview["d7"] == 0
        assert overview["d30_eligible"] == 0
        assert overview["d30"] is None
    finally:
        analytics.close()


def test_release_windows_are_matched_28_days_and_override_period():
    rows = session("pre", "pre", PRE_START)
    rows += session("outside", "outside", PRE_START - pd.Timedelta(days=1))
    rows += session("post", "post", POST_START, list(FUNNEL_STEPS[:4]) + ["betslip_abandoned"])
    rows += session("far", "far", POST_START + pd.Timedelta(days=28))
    analytics = model(rows)
    try:
        comparison = analytics.release_comparison(Filters(period="Experiment")).set_index("group")
        assert comparison.loc["All", "pre_betslip_sessions"] == 1
        assert comparison.loc["All", "post_betslip_sessions"] == 1
        assert comparison.loc["All", "delta_pp"] == -100
    finally:
        analytics.close()


def test_friction_compares_behavior_prevalence_with_correct_denominators():
    rows = session("a1", "a1", PRE_START, list(FUNNEL_STEPS[:4]) + ["odds_changed", "betslip_abandoned"])
    rows += session("a2", "a2", PRE_START, list(FUNNEL_STEPS[:4]) + ["betslip_abandoned"])
    rows += session("c1", "c1", PRE_START)
    rows += session("no", "no", PRE_START, ["event_opened"])
    analytics = model(rows)
    try:
        row = analytics.friction().set_index("behavior").loc["Odds changed"]
        assert row.abandoned_total == 2 and row.completed_total == 1
        assert row.abandoned_rate == .5 and row.completed_rate == 0
        assert row.difference_pp == 50
        assert pd.isna(row.ratio)
    finally:
        analytics.close()


def test_experiment_uses_first_exposure_before_filters_and_no_repeat_users():
    rows = session("u1", "a1", EXPERIMENT_START,
                    list(FUNNEL_STEPS[:4]) + ["betslip_abandoned"], variant="A", platform="Android")
    rows += session("u1", "a2", EXPERIMENT_START + pd.Timedelta(days=1),
                    variant="A", platform="Desktop Web", status="returning")
    rows += session("u2", "b1", EXPERIMENT_START, variant="B", platform="Desktop Web")
    rows += session("u2", "b2", EXPERIMENT_START + pd.Timedelta(days=1), variant="B", status="returning")
    analytics = model(rows)
    try:
        result = analytics.experiment()
        summary = result["summary"].set_index("variant")
        assert summary.loc["A", "users"] == 1 and summary.loc["A", "conversions"] == 0
        assert summary.loc["B", "users"] == 1 and summary.loc["B", "conversions"] == 1
        desktop = analytics.experiment(Filters(platforms=("Desktop Web",)))["summary"].set_index("variant")
        assert desktop.loc["A", "users"] == 0  # cannot substitute second exposure
        assert desktop.loc["B", "users"] == 1
        returning = analytics.experiment(Filters(statuses=("returning",)))
        assert returning["summary"].users.sum() == 0
        assert result["srm_p_value"] == 1
    finally:
        analytics.close()


@pytest.mark.parametrize("successes,total", [(0, 100), (100, 100), (0, 1), (1, 1)])
def test_degenerate_identical_arms_do_not_claim_significance(successes, total):
    result = compare_proportions(successes, total, successes, total)
    assert result["absolute_uplift_pp"] == 0
    assert result["p_value"] == 1
    assert result["significant"] is False
    assert result["ci_low_pp"] < 0 < result["ci_high_pp"]


def test_missing_arm_and_invalid_counts():
    result = compare_proportions(0, 0, 10, 20)
    assert result["p_value"] is None and result["ci_low_pp"] is None
    assert result["absolute_uplift_pp"] is None
    with pytest.raises(ValueError):
        compare_proportions(4, 3, 1, 2)
    with pytest.raises(ValueError):
        compare_proportions(-1, 10, 1, 2)
    with pytest.raises(ValueError):
        compare_proportions(.5, 10, 1, 2)


def test_two_proportion_statistic_and_newcombe_interval():
    result = compare_proportions(400, 1000, 500, 1000)
    assert result["absolute_uplift_pp"] == pytest.approx(10)
    assert result["relative_uplift"] == pytest.approx(.25)
    assert result["p_value"] == pytest.approx(6.967931072849831e-6, rel=1e-8)
    assert result["ci_low_pp"] > 5
    assert result["ci_high_pp"] < 15
    assert result["significant"]
    assert result["inference_method"] == "Pooled two-proportion z test"


def test_sparse_cells_use_exact_inference():
    result = compare_proportions(0, 1, 1, 1)
    assert result["inference_method"] == "Fisher exact"
    assert result["p_value"] == 1
    assert result["low_expected_counts"]
    assert not result["significant"]


def test_empty_filters_are_safe_across_every_public_aggregation(valid_model):
    f = Filters(markets=("missing",))
    assert valid_model.filtered_sessions(f).empty
    assert valid_model.overview(f)["conversion"] is None
    assert valid_model.overview(f)["d7"] is None
    assert valid_model.funnel(f).users.sum() == 0
    assert valid_model.daily_conversion(f).empty
    assert valid_model.segments("platform", f).empty
    assert valid_model.retention(f).empty
    assert valid_model.retention(f, "activity").empty
    assert valid_model.journey_sessions(f).empty
    assert valid_model.experiment(f)["effect"]["p_value"] is None
    assert valid_model.friction(f).abandoned_total.sum() == 0
    assert valid_model.findings(f)[0]["kind"] == "neutral"
    assert valid_model.release_comparison(f).pre_sessions.sum() == 0


def test_journey_timeline_and_unknown_session(valid_model):
    journey = valid_model.journey("s1")
    assert journey.timestamp.is_monotonic_increasing
    assert journey.seconds_since_previous.iloc[0] == 0
    assert journey.seconds_since_previous.iloc[1] == 5
    assert valid_model.journey("nonexistent").empty


def test_quality_surfaces_corrupted_raw_data():
    rows = session("u1", "s1", PRE_START,
                    list(FUNNEL_STEPS[:4]) + ["odds_changed", *FUNNEL_STEPS[4:]])
    # Mutate independently detectable defects, with the raw source still intact.
    rows[0]["app_version"] = "unknown-version"
    odds = next(row for row in rows if row["event_name"] == "odds_changed")
    odds["old_odds"] = None
    odds["timestamp"] = pd.Timestamp(PRE_START) - pd.Timedelta(seconds=1)
    bet = next(row for row in rows if row["event_name"] == "bet_placed")
    bet["stake"] = None
    rows.append(dict(rows[-1]))
    missing = dict(rows[1], event_id="broken", user_id=None, timestamp=DATA_END + pd.Timedelta(days=1))
    rows.append(missing)
    analytics = model(rows)
    try:
        checks = analytics.quality().set_index("check")
        for name in ("Missing event/user/session IDs", "Duplicate event IDs", "Unknown app versions",
                     "Missing or out-of-range timestamps", "Missing or invalid bet parameters",
                     "Missing or invalid odds parameters", "Odds changes inside open betslip",
                     "Terminal and betslip cardinality", "Consistent session identity"):
            assert checks.loc[name, "status"] == "FAIL", name
    finally:
        analytics.close()


def test_session_filter_includes_all_events_across_midnight():
    rows = session("u1", "s1", PRE_START + pd.Timedelta(days=27, hours=23, minutes=59, seconds=40))
    analytics = model(rows)
    try:
        assert analytics.funnel(Filters(period="Pre-release")).users.iloc[-1] == 1
        assert analytics.funnel(Filters(period="Post-release")).users.iloc[-1] == 0
    finally:
        analytics.close()


def test_activity_cohort_anchors_first_qualifying_session():
    rows = session("u1", "first", PRE_START, platform="Desktop Web")
    rows += session("u1", "android", POST_START, platform="Android", status="returning")
    rows += session("u1", "return", POST_START + pd.Timedelta(days=7), platform="Desktop Web", status="returning")
    analytics = model(rows)
    try:
        f = Filters(period="Post-release", platforms=("Android",))
        assert analytics.retention(f, "acquisition").empty
        activity = analytics.retention(f, "activity")
        assert activity.cohort_size.sum() == 1
        assert activity.d7.iloc[0] == 1
    finally:
        analytics.close()


def test_empty_event_source_retains_usable_schemas(valid_model):
    events = valid_model.con.execute("SELECT * FROM raw_events LIMIT 0").df()
    analytics = Analytics(valid_model.users.head(0), events)
    try:
        assert analytics.sessions.empty
        assert analytics.overview()["active_players"] == 0
        assert analytics.retention().empty
        assert analytics.experiment()["summary"].users.sum() == 0
        checks = analytics.quality().set_index("check")
        assert checks.loc["Dataset has observations", "failures"] == 1
        assert checks.drop("Dataset has observations").failures.sum() == 0
    finally:
        analytics.close()


def test_parquet_facts_cache_is_isolated_and_invalidates_changed_source(valid_model, tmp_path):
    users = tmp_path / "users.parquet"
    events = tmp_path / "events.parquet"
    raw = valid_model.con.execute("SELECT * FROM raw_events").df()
    valid_model.users.to_parquet(users, index=False)
    raw.to_parquet(events, index=False)
    first = Analytics(users, events)
    first.sessions["converted"] = False
    first.close()
    second = Analytics(users, events)
    try:
        assert second.overview()["bets"] == 1
        assert second.quality().failures.sum() == 0
    finally:
        second.close()
    raw[raw.session_id.eq("s1")].to_parquet(events, index=False)
    changed = Analytics(users, events)
    try:
        assert changed.overview()["sessions"] == 1
    finally:
        changed.close()


def test_funnel_units_distinguish_users_from_repeated_session_losses():
    rows = session("u1", "full1", PRE_START)
    rows += session("u1", "short", PRE_START + pd.Timedelta(days=1), ["event_opened", "market_selected"], status="returning")
    rows += session("u2", "full2", PRE_START)
    analytics = model(rows)
    try:
        funnel = analytics.funnel()
        assert funnel.user_total_conversion.iloc[-1] == 1
        assert funnel.session_total_conversion.iloc[-1] == pytest.approx(2/3)
        assert funnel.session_step_conversion.iloc[2] == pytest.approx(2/3)
        empty = analytics.funnel(Filters(markets=("absent",)))
        assert pd.isna(empty.step_conversion.iloc[0])
        assert pd.isna(empty.session_step_conversion.iloc[0])
    finally:
        analytics.close()


def test_left_truncated_existing_player_is_not_a_new_acquisition(valid_model):
    users = valid_model.users.copy()
    users["acquired_at"] = DATA_START - pd.Timedelta(days=30)
    raw = valid_model.con.execute("SELECT * FROM raw_events").df()
    analytics = Analytics(users, raw, observation_start=DATA_START, observation_end=DATA_END)
    try:
        assert analytics.retention(cohort_type="acquisition").empty
        assert analytics.retention(cohort_type="activity").cohort_size.sum() == 2
        check = analytics.quality().set_index("check").loc["Acquisition matches first observed activity"]
        assert check.failures == 0
    finally:
        analytics.close()


def test_unknown_capture_end_never_manufactures_mature_nonreturners(valid_model):
    raw = valid_model.con.execute("SELECT * FROM raw_events").df()
    analytics = Analytics(valid_model.users, raw)
    try:
        assert analytics.overview()["d1_eligible"] == 0
        assert analytics.overview()["d7"] is None
        assert "unknown" in analytics.observation_definition.lower()
        assert analytics.retention().cohort_size.sum() == 2
    finally:
        analytics.close()


def test_cohort_week_is_split_at_release_using_actual_anchors():
    rows = session("pre", "p", RELEASE_DATE - pd.Timedelta(days=1))
    rows += session("post", "q", RELEASE_DATE)
    analytics = model(rows)
    try:
        cohort = analytics.retention()
        assert cohort.cohort.nunique() == 1
        assert len(cohort) == 2
        assert set(cohort.release_era) == {"Pre-release", "Post-release"}
        assert cohort.anchor_start.is_monotonic_increasing
        assert cohort.release_era.tolist() == ["Pre-release", "Post-release"]
        assert cohort.anchor_start.equals(cohort.anchor_end)
        assert cohort.d7_retained.sum() == 0
        assert cohort.d7_eligible.sum() == 2
    finally:
        analytics.close()


def test_segment_retention_freezes_activity_anchor_and_allows_other_platform_returns():
    rows = session("u1", "a", PRE_START, platform="Android")
    rows += session("u1", "d", PRE_START + pd.Timedelta(days=7), platform="Desktop Web", status="returning")
    analytics = model(rows)
    try:
        table = analytics.segments("platform", Filters(period="Pre-release")).set_index("segment")
        assert table.loc["Android", "cohort_users"] == 1
        assert table.loc["Android", "d7"] == 1
        assert table.loc["Desktop Web", "users"] == 1
        assert table.loc["Desktop Web", "cohort_users"] == 0
        assert pd.isna(table.loc["Desktop Web", "d7"])
        selected = analytics.segments("platform", Filters(period="Pre-release", platforms=("Desktop Web",)))
        assert selected.cohort_users.sum() == 1
    finally:
        analytics.close()


def test_paired_user_bootstrap_preserves_pre_post_covariance():
    rows = []
    for i in range(30):
        steps = list(FUNNEL_STEPS) if i < 15 else [*FUNNEL_STEPS[:4], "betslip_abandoned"]
        rows += session(f"u{i}", f"pre{i}", PRE_START, steps)
        rows += session(f"u{i}", f"post{i}", POST_START, steps, status="returning")
    analytics = model(rows)
    try:
        result = analytics.release_comparison(with_uncertainty=True).set_index("group").loc["All"]
        # Every user's outcome is identical across periods. Paired resampling
        # retains a zero contrast; independent period resampling would not.
        assert result.ci_low_pp == 0
        assert result.ci_high_pp == 0
    finally:
        analytics.close()


def test_platform_standardization_identifies_a_mix_only_shift():
    rows = []
    for era, date, specs in (("pre", PRE_START, [("Android", 10, 4), ("Desktop Web", 10, 8)]),
                             ("post", POST_START, [("Android", 90, 36), ("Desktop Web", 10, 8)])):
        for platform, total, converted in specs:
            for i in range(total):
                uid = f"{era}-{platform}-{i}"
                steps = list(FUNNEL_STEPS) if i < converted else [*FUNNEL_STEPS[:4], "betslip_abandoned"]
                rows += session(uid, uid, date, steps, platform=platform)
    analytics = model(rows)
    try:
        row = analytics.release_comparison().set_index("group").loc["All"]
        assert row.delta_pp == pytest.approx(-16)
        assert row.standardized_delta_pp == pytest.approx(0)
        assert row.standardization_coverage == 1
    finally:
        analytics.close()


def test_holm_adjustment_is_family_wise_and_preserves_missing_tests():
    assert _holm([.01, .04, .03, None]) == pytest.approx([.04, .09, .09, None])


def test_experiment_exposure_and_guardrail_use_betslip_date_across_midnight():
    # Bet opening occurs after midnight, despite a session starting the prior day.
    start = EXPERIMENT_START - pd.Timedelta(seconds=40)
    rows = session("a", "a1", start, variant="A")
    rows += session("a", "a2", EXPERIMENT_START + pd.Timedelta(days=7), ["event_opened"], status="returning")
    rows += session("b", "b1", start, [*FUNNEL_STEPS[:4], "betslip_abandoned"], variant="B")
    # An abandoned acquisition has fewer funding events, so move this opening
    # past midnight explicitly while preserving strict event chronology.
    b_rows = [r for r in rows if r["session_id"] == "b1"]
    for row in b_rows:
        row["timestamp"] += pd.Timedelta(seconds=15)
    analytics = model(rows)
    try:
        result = analytics.experiment()
        assert result["summary"].users.sum() == 2
        guard = result["guardrail"]["summary"].set_index("variant")
        assert guard.loc["A", "conversions"] == 1
        assert guard.loc["B", "conversions"] == 0
        assert guard.users.sum() == 2
    finally:
        analytics.close()


def test_guardrail_right_censors_from_exposure_date():
    rows = session("u", "s", EXPERIMENT_START, variant="A")
    original = model(rows)
    raw = original.con.execute("SELECT * FROM raw_events").df()
    analytics = Analytics(original.users, raw, observation_start=EXPERIMENT_START,
                          observation_end=EXPERIMENT_START + pd.Timedelta(days=6))
    try:
        guard = analytics.experiment()["guardrail"]
        assert guard["exposed_users"] == 1
        assert guard["eligible_users"] == 0
        assert guard["effect"]["absolute_uplift_pp"] is None
    finally:
        original.close()
        analytics.close()


def test_quality_checks_funding_duration_and_selection_invariants():
    steps = [*FUNNEL_STEPS[:4], "deposit_started", "deposit_failed", *FUNNEL_STEPS[4:]]
    rows = session("u", "s", PRE_START, steps)
    for row in rows:
        if row["event_name"] == "bet_placed":
            row["time_in_betslip"] += 1
        if row["event_name"] == "betslip_opened":
            row["selections_count"] = 2
    analytics = model(rows)
    try:
        checks = analytics.quality().set_index("check")
        for name in ("Failed deposit recovered before bet", "Betslip duration matches timestamps",
                     "Selection count reconciliation", "Bet type matches selection count"):
            assert checks.loc[name, "failures"] > 0, name
    finally:
        analytics.close()


def test_quality_accepts_explicit_funding_recovery_and_nullable_early_sport():
    steps = [*FUNNEL_STEPS[:4], "deposit_started", "deposit_failed", "deposit_started", "deposit_completed", *FUNNEL_STEPS[4:]]
    rows = session("u", "s", PRE_START, steps)
    for row in rows:
        if row["event_name"] in {"registration_started", "registration_completed", "deposit_started", "deposit_completed", "deposit_failed", "sportsbook_opened", "session_ended"}:
            row["sport"] = row["sportsbook_category"] = None
    analytics = model(rows)
    try:
        assert analytics.quality().failures.sum() == 0
    finally:
        analytics.close()


def test_quality_detects_deposit_completion_without_start_and_missing_acquisition(valid_model):
    raw = valid_model.con.execute("SELECT * FROM raw_events WHERE event_name!='deposit_started'").df()
    users = pd.concat([valid_model.users, valid_model.users.iloc[:1].assign(user_id="missing", acquired_at=PRE_START)], ignore_index=True)
    analytics = Analytics(users, raw, observation_start=DATA_START, observation_end=DATA_END)
    try:
        checks = analytics.quality().set_index("check")
        assert checks.loc["Deposit attempt sequencing", "failures"] == 1
        assert checks.loc["Acquisition matches first observed activity", "failures"] == 1
    finally:
        analytics.close()


def test_omnibus_tests_effect_differences_and_holm_covers_all_views():
    def experiment_rows(desktop_b):
        rows = []
        for platform, a_success, b_success in (("Android", 20, 40), ("Desktop Web", 40, desktop_b)):
            for variant, successes in (("A", a_success), ("B", b_success)):
                for i in range(80):
                    uid = f"{platform}-{variant}-{i}"
                    steps = list(FUNNEL_STEPS) if i < successes else [*FUNNEL_STEPS[:4], "betslip_abandoned"]
                    rows += session(uid, uid, EXPERIMENT_START, steps, platform=platform, variant=variant)
        return rows
    equal = model(experiment_rows(60))
    different = model(experiment_rows(40))
    try:
        equal_result = equal.experiment()
        changed_result = different.experiment()
        assert equal_result["interaction"]["statistic"] == pytest.approx(0, abs=1e-12)
        assert equal_result["interaction"]["p_value"] == pytest.approx(1)
        assert changed_result["interaction"]["statistic"] > equal_result["interaction"]["statistic"]
        assert changed_result["interaction"]["df"] == 1
        assert changed_result["interaction"]["p_adjusted"] >= changed_result["interaction"]["p_value"]
        table = changed_result["heterogeneity"]
        assert (table.p_adjusted >= table.p_value).all()
        assert (table.ci_low_pp <= table.delta_pp).all()
        assert (table.ci_high_pp >= table.delta_pp).all()
        assert changed_result["overall_srm_p_value"] == 1
    finally:
        equal.close()
        different.close()


def test_manifest_same_size_without_matching_hash_cannot_declare_complete_capture(valid_model, tmp_path):
    import json
    users = tmp_path / "users.parquet"
    events = tmp_path / "events.parquet"
    valid_model.users.to_parquet(users, index=False)
    valid_model.con.execute("SELECT * FROM raw_events").df().to_parquet(events, index=False)
    (tmp_path / "manifest.json").write_text(json.dumps({
        "configuration": {"data_start": str(DATA_START), "data_end": str(DATA_END)},
        "files": {"events": {"bytes": events.stat().st_size, "sha256": "wrong"}},
    }), encoding="utf-8")
    analytics = Analytics(users, events)
    try:
        assert analytics.observation_end is None
        assert analytics.overview()["d7_eligible"] == 0
    finally:
        analytics.close()
