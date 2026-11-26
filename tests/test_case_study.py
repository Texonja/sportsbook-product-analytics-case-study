"""Boundary checks for the bounded release presentation."""
from dataclasses import replace
import pandas as pd
import pytest
from sportsbook_lab import case_study
from sportsbook_lab.analytics import Analytics, Filters
from sportsbook_lab.config import POST_START
from sportsbook_lab.data import ensure_data
from test_analytics import model, session

@pytest.fixture(scope="module")
def analysis():
    paths = ensure_data()
    a = Analytics(paths["users"], paths["events"])
    yield a
    a.close()

def test_retention_cutoff_excludes_later_returns_without_changing_research_cache():
    a = model(session("u", "first", POST_START) +
              session("u", "d30", POST_START + pd.Timedelta(days=30), status="returning") +
              session("v", "late", POST_START + pd.Timedelta(days=1)) +
              session("v", "later", POST_START + pd.Timedelta(days=31), status="returning"))
    try:
        full = a.retention(Filters()).d30_retained.sum()
        bounded = case_study.retention(a)
        assert full == 2
        assert bounded.d30_eligible.sum() == 1
        assert bounded.d30_retained.sum() == 1
        assert a.retention(Filters()).d30_retained.sum() == full
        assert a.retention(Filters(), followup_end=POST_START).d1_eligible.sum() == 0
    finally:
        a.close()

@pytest.mark.parametrize("filters", [Filters(period="Experiment"), Filters(period="All activity"), Filters(statuses=("new",))])
def test_removed_selection_cannot_reenter_case(filters):
    with pytest.raises(ValueError):
        case_study.validate_selection(filters)

def test_examples_match_every_friction_denominator(analysis):
    filters = Filters(period="Post-release", platforms=("Android",))
    for row in analysis.friction(filters).itertuples():
        for converted, count in ((False, row.abandoned_with), (True, row.completed_with)):
            examples = case_study.example_sessions(analysis, filters, row.behavior, converted)
            assert len(examples) == count
            assert examples.session_start.is_monotonic_increasing
            assert examples.session_id.is_unique
            assert examples.platform.eq("Android").all()
    with pytest.raises(KeyError):
        case_study.example_sessions(analysis, filters, "Unknown behaviour")

@pytest.mark.parametrize("period", ["Pre-release", "Post-release"])
def test_presentation_retention_recomputes_raw_exact_dates(analysis, period):
    f = Filters(period=period, platforms=("Android",))
    anchors = analysis.con.execute("""
        SELECT e.user_id, min(e.timestamp)::DATE AS anchor
        FROM events e
        WHERE e.event_name='registration_completed' AND e.platform='Android'
        GROUP BY e.user_id
    """).df()
    start, end = (("2025-07-18", "2025-08-14") if period == "Pre-release" else ("2025-08-15", "2025-09-11"))
    anchors = anchors.loc[anchors.anchor.between(pd.Timestamp(start), pd.Timestamp(end))]
    activity = analysis.con.execute("SELECT DISTINCT user_id, min(timestamp)::DATE AS date FROM events GROUP BY user_id, session_id").df()
    days = pd.MultiIndex.from_frame(activity[["user_id", "date"]])
    result = case_study.retention(analysis, f)
    assert result.cohort_size.sum() == len(anchors)
    for day in (1, 7, 30):
        target = anchors.anchor + pd.Timedelta(days=day)
        eligible = target.le(pd.Timestamp("2025-09-14"))
        returned = pd.MultiIndex.from_arrays([anchors.user_id, target]).isin(days) & eligible
        assert result[f"d{day}_eligible"].sum() == eligible.sum()
        assert result[f"d{day}_retained"].sum() == returned.sum()

def test_no_experiment_result_or_persona_in_presentation_report(analysis):
    from sportsbook_lab.report import build_report
    result = build_report(analysis, ensure_data()["metadata"])
    assert "experiment" not in result and "priorities" not in result
    assert result["followup_end"] == "2025-09-14"


@pytest.mark.parametrize("platform", ["Android", "iOS", "Mobile Web", "Desktop Web"])
def test_selected_platform_has_one_comparison_population_with_unchanged_counts(analysis, platform):
    selected = case_study.release_comparison(analysis, Filters(period="Post-release", platforms=(platform,)))
    assert selected.group.tolist() == [platform]
    row = selected.iloc[0]
    for key, period in (("pre", "Pre-release"), ("post", "Post-release")):
        sessions = analysis.filtered_sessions(Filters(period=period, platforms=(platform,)))
        betslips = int(sessions.has_betslip.sum())
        completed = int((sessions.has_betslip & sessions.converted).sum())
        assert row[f"{key}_betslip_sessions"] == betslips
        assert row[f"{key}_conversion"] == pytest.approx(completed / betslips)


def test_default_comparison_retains_mobile_desktop_context(analysis):
    assert case_study.release_comparison(analysis).group.tolist() == ["All", "Mobile", "Desktop"]


@pytest.mark.parametrize("platforms", [(), ("Android",)])
def test_friction_finding_names_its_actual_population(analysis, platforms):
    filters = Filters(period="Post-release", platforms=platforms)
    finding = next(row for row in case_study.signals(analysis, filters) if "Odds changes:" in row["title"])
    scope = "Android" if platforms else "All platforms"
    odds = analysis.friction(filters).set_index("behavior").loc["Odds changed"]
    assert finding["title"].startswith(scope + " · Odds changes:")
    assert f"{int(odds.abandoned_with):,}/{int(odds.abandoned_total):,}" in finding["evidence"]
    assert f"{int(odds.completed_with):,}/{int(odds.completed_total):,}" in finding["evidence"]


def test_fixed_platform_groups_add_up_but_status_groups_overlap(analysis):
    assert analysis.sessions.groupby("user_id", observed=True).platform.nunique().eq(1).all()
    selected = analysis.filtered_sessions(Filters(period="Post-release"))
    total = selected.user_id.nunique()
    assert selected.groupby("platform", observed=True).user_id.nunique().sum() == total
    assert selected.groupby("new_vs_returning", observed=True).user_id.nunique().sum() > total
