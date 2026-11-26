"""Validate the incident in calculated data, independently of dashboard prose.

These use the repository's default deterministic dataset. Numerical findings
are calculated at runtime; tests assert meaningful direction and structure.
"""

from pathlib import Path
import json
import sys

import pandas as pd
import pytest

from sportsbook_lab.analytics import Analytics, Filters
from sportsbook_lab.config import DATA_END, EXPERIMENT_END, EXPERIMENT_START
from sportsbook_lab.data import ensure_data
from sportsbook_lab.tracking import TRACKING_PLAN


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
MOBILE = ("Android", "iOS", "Mobile Web")


@pytest.fixture(scope="module")
def analysis():
    paths = ensure_data(DATA_DIR)
    engine = Analytics(paths["users"], paths["events"])
    yield engine
    engine.close()


def comparison_row(analysis: Analytics, group: str, **dimensions):
    comparison = analysis.release_comparison(Filters(**dimensions))
    matching = comparison.loc[comparison["group"] == group]
    assert len(matching) == 1
    return matching.iloc[0]


def weighted_retention(cohorts: pd.DataFrame, horizon: str) -> float:
    eligible = cohorts[f"{horizon}_eligible"]
    assert eligible.sum() > 0, f"No eligible players for {horizon}"
    return float((cohorts[horizon].fillna(0) * eligible).sum() / eligible.sum())


def first_experiment_exposures(analysis: Analytics) -> pd.DataFrame:
    """Derive eligibility from raw betslip timestamps, not session start dates."""
    exposures = analysis.con.execute("""
        SELECT user_id, session_id, min(timestamp) AS exposure_at
        FROM events WHERE event_name='betslip_opened'
        GROUP BY user_id, session_id
    """).fetchdf()
    exposures = exposures.loc[
        exposures["exposure_at"].ge(EXPERIMENT_START)
        & exposures["exposure_at"].lt(EXPERIMENT_END + pd.Timedelta(days=1))
    ]
    first = exposures.sort_values(["exposure_at", "session_id"]).drop_duplicates("user_id")
    return first.merge(
        analysis.sessions[["user_id", "session_id", "experiment_variant", "converted"]],
        on=["user_id", "session_id"], validate="one_to_one",
    )


def test_mobile_incident_is_visible_in_events_and_desktop_is_comparatively_stable(analysis):
    overall = comparison_row(analysis, "All")
    mobile = comparison_row(analysis, "Mobile")
    desktop = comparison_row(analysis, "Desktop")
    assert overall["post_conversion"] < overall["pre_conversion"]
    assert mobile["post_conversion"] < mobile["pre_conversion"]
    assert mobile["delta_pp"] < desktop["delta_pp"]
    assert abs(desktop["delta_pp"]) < abs(mobile["delta_pp"]) / 3
    assert min(mobile["pre_betslip_sessions"], mobile["post_betslip_sessions"]) > 1000


def test_high_frequency_and_returning_mobile_players_have_larger_declines(analysis):
    high_frequency = comparison_row(analysis, "Mobile", segments=("high-frequency",))
    casual = comparison_row(analysis, "Mobile", segments=("casual",))
    returning = comparison_row(analysis, "Mobile", statuses=("returning",))
    new = comparison_row(analysis, "Mobile", statuses=("new",))
    assert high_frequency["delta_pp"] < casual["delta_pp"]
    assert returning["delta_pp"] < new["delta_pp"]


def test_odds_changes_are_associated_with_mobile_abandonment(analysis):
    rows = analysis.friction(Filters(period="Post-release", platforms=MOBILE))
    odds = rows.loc[rows["behavior"] == "Odds changed"].iloc[0]
    assert odds["abandoned_total"] > 0 and odds["completed_total"] > 0
    assert odds["abandoned_rate"] > odds["completed_rate"]
    assert odds["difference_pp"] > 0
    assert odds["ratio"] > 1
    assert odds["difference_pp"] == pytest.approx(
        100 * (odds["abandoned_with"] / odds["abandoned_total"]
               - odds["completed_with"] / odds["completed_total"])
    )


def test_d7_retention_has_a_smaller_secondary_decline(analysis):
    pre = analysis.retention(Filters(period="Pre-release"), cohort_type="acquisition")
    post = analysis.retention(Filters(period="Post-release"), cohort_type="acquisition")
    d7_delta = weighted_retention(post, "d7") - weighted_retention(pre, "d7")
    conversion_delta = comparison_row(analysis, "All")["delta_pp"] / 100
    assert conversion_delta < d7_delta < 0


def test_quality_contract_and_tracking_plan_cover_generated_events(analysis):
    quality = analysis.quality()
    assert not quality.empty
    assert set(quality["status"]) == {"PASS"}, quality.to_string(index=False)
    assert quality["failures"].sum() == 0
    assert (quality["checked"] > 0).all()
    tracked_events = {entry["event"] for entry in TRACKING_PLAN}
    generated_events = set(
        analysis.con.execute("SELECT DISTINCT event_name FROM events").fetchdf()["event_name"]
    )
    assert generated_events == tracked_events
    assert len(tracked_events) == len(TRACKING_PLAN)
    assert all(set(entry) == {"event", "trigger", "event_parameters", "purpose", "validation_notes"}
               and all(entry.values()) for entry in TRACKING_PLAN)


def test_experiment_uses_one_first_exposure_outcome_per_player(analysis):
    result = analysis.experiment(Filters(), dimension="device_group")
    summary = result["summary"].set_index("variant")
    assert set(summary.index) == {"A", "B"}
    assert (summary["users"] > 0).all()
    assert (summary["conversions"] <= summary["users"]).all()
    assert (summary["conversions"] >= 0).all()
    first = first_experiment_exposures(analysis)
    assert summary["users"].sum() == len(first)
    for variant in ("A", "B"):
        arm_sessions = first.loc[first["experiment_variant"] == variant]
        assert summary.loc[variant, "users"] == len(arm_sessions)
        assert summary.loc[variant, "conversions"] == arm_sessions["converted"].sum()
    for _, arm in summary.iterrows():
        assert arm["conversion"] == pytest.approx(arm["conversions"] / arm["users"])
    calculated_uplift = 100 * (summary.loc["B", "conversion"] - summary.loc["A", "conversion"])
    assert result["effect"]["absolute_uplift_pp"] == pytest.approx(calculated_uplift)
    # Do not require significance: it must follow from the generated sample.
    assert 0 <= result["effect"]["p_value"] <= 1


def test_reported_retention_matches_raw_user_day_membership(analysis):
    """Verify the KPI from raw identities and session days, without cohort helpers."""
    anchors = analysis.users[["user_id", "acquired_at"]].copy()
    anchors["anchor_day"] = anchors["acquired_at"].dt.normalize()
    observed = pd.MultiIndex.from_frame(
        analysis.sessions[["user_id", "session_date"]].drop_duplicates()
    )
    overview = analysis.overview(Filters(period="All activity"))
    for horizon in (1, 7, 30):
        target = anchors["anchor_day"] + pd.Timedelta(days=horizon)
        eligible = target.le(DATA_END)
        lookups = pd.MultiIndex.from_arrays([anchors["user_id"], target])
        retained = lookups.isin(observed) & eligible
        assert overview[f"d{horizon}_eligible"] == int(eligible.sum())
        assert overview[f"d{horizon}"] == pytest.approx(retained.sum() / eligible.sum())


def test_selected_retention_days_do_not_have_isolated_artificial_spikes(analysis):
    """A generator regression heuristic, not a claim of real-world calibration.

    Compare the same mature acquisition population on neighboring days. A
    selected KPI day must not greatly exceed both immediate neighbors simply
    because the generator rewards the horizons shown on the dashboard.
    """
    anchors = analysis.users[["user_id", "acquired_at"]].copy()
    anchors["anchor_day"] = anchors["acquired_at"].dt.normalize()
    anchors = anchors.loc[anchors["anchor_day"] <= DATA_END - pd.Timedelta(days=31)]
    assert len(anchors) > 1000
    observed = pd.MultiIndex.from_frame(
        analysis.sessions[["user_id", "session_date"]].drop_duplicates()
    )
    rates = {}
    for horizon in (6, 7, 8, 29, 30, 31):
        targets = anchors["anchor_day"] + pd.Timedelta(days=horizon)
        lookups = pd.MultiIndex.from_arrays([anchors["user_id"], targets])
        rates[horizon] = lookups.isin(observed).mean()
    for horizon in (7, 30):
        assert rates[horizon] < 2 * max(rates[horizon - 1], rates[horizon + 1]), rates


def test_bets_require_initial_funding_or_recovery_after_topup_failure(analysis):
    funding = analysis.con.execute("""
        SELECT session_id,
            first(new_vs_returning ORDER BY timestamp) AS player_status,
            max(timestamp) FILTER (WHERE event_name='bet_placed') AS bet_at,
            max(timestamp) FILTER (WHERE event_name='deposit_failed') AS failure_at,
            max(timestamp) FILTER (WHERE event_name='deposit_completed') AS completed_at
        FROM events GROUP BY session_id
    """).fetchdf()
    bets = funding.loc[funding["bet_at"].notna()]
    first_bets = bets.loc[bets["player_status"].eq("new")]
    assert len(first_bets) > 0
    assert first_bets["completed_at"].notna().all()
    assert (first_bets["completed_at"] < first_bets["bet_at"]).all()
    recovered = bets.loc[bets["failure_at"].notna()]
    assert len(recovered) > 0, "The simulation should include successful funding recovery journeys"
    assert (recovered["completed_at"] > recovered["failure_at"]).all()
    assert (recovered["completed_at"] < recovered["bet_at"]).all()


def test_experiment_guardrail_recomputes_exact_day_return_from_first_exposure(analysis):
    sessions = analysis.sessions
    first = first_experiment_exposures(analysis)
    first["target"] = first["exposure_at"].dt.normalize() + pd.Timedelta(days=7)
    first = first.loc[first["target"].le(DATA_END)]
    observed = pd.MultiIndex.from_frame(sessions[["user_id", "session_date"]].drop_duplicates())
    first["returned"] = pd.MultiIndex.from_arrays([first["user_id"], first["target"]]).isin(observed)
    result = analysis.experiment(Filters())
    guardrail = result["guardrail"]
    assert guardrail["eligible_users"] == len(first)
    summary = guardrail["summary"].set_index("variant")
    for variant in ("A", "B"):
        arm = first.loc[first["experiment_variant"].eq(variant)]
        assert summary.loc[variant, "users"] == len(arm)
        assert summary.loc[variant, "conversions"] == arm["returned"].sum()
    assert "retrospective" in result["planning"]["policy"].lower()


def test_generated_report_is_current_and_check_mode_cannot_rebuild_data(analysis, tmp_path, monkeypatch):
    from sportsbook_lab import report

    manifest = json.loads((DATA_DIR / "manifest.json").read_text(encoding="utf-8"))
    expected = report.build_report(analysis, manifest)
    assert expected["dataset_fingerprint"] == manifest["fingerprint"]
    assert expected["counts"]["players"] == len(analysis.users)
    saved = json.loads((report.REPORT_DIR / "default-results.json").read_text(encoding="utf-8"))
    assert saved == expected, "Regenerate the published report after changing data or analytical code"

    for filename, body in report.report_contents(expected).items():
        (tmp_path / filename).write_text(body, encoding="utf-8")
    monkeypatch.setattr(report, "REPORT_DIR", tmp_path)

    def read_only_data(*args, **kwargs):
        assert kwargs.get("rebuild") is False, "--check must not repair or generate data"
        return {"users": DATA_DIR / "users.parquet", "events": DATA_DIR / "events.parquet", "metadata": manifest}

    monkeypatch.setattr(report, "ensure_data", read_only_data)
    monkeypatch.setattr(sys, "argv", ["sportsbook_lab.report", "--check"])
    report.main()
    stale = tmp_path / "default-findings.md"
    stale.write_text(stale.read_text(encoding="utf-8") + "\nStale edit.\n", encoding="utf-8")
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    with pytest.raises(SystemExit) as failure:
        report.main()
    assert failure.value.code == 1
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before
