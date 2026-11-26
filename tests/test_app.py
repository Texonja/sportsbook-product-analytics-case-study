"""Exercise the shipped five-page presentation, including its denominators."""
from pathlib import Path
import json
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest
from sportsbook_lab.ui import PAGES

APP = Path(__file__).resolve().parents[1] / "app.py"

def assert_loaded(app, context):
    assert not app.exception, f"{context}: {[str(e.message) for e in app.exception]}"
    assert len(app.main) > 0

def navigate(app, page):
    app.radio(key="page").set_value(page).run()
    assert_loaded(app, page)
    return app

def rendered_text(app):
    return "\n".join(getattr(e.proto, "body", "") for kind in ("html", "markdown", "caption", "info", "warning", "success") for e in app.get(kind))

def test_five_pages_two_filters_and_contextual_examples():
    app = AppTest.from_file(str(APP), default_timeout=180).run()
    assert_loaded(app, "launch")
    assert list(app.radio(key="page").options) == list(PAGES)
    assert len(PAGES) == 5
    assert app.selectbox(key="period_filter").options == ["Pre-release", "Post-release"]
    assert {s.label for s in app.selectbox} == {"Observation period", "Platform"}
    for period in ("Pre-release", "Post-release"):
        app.selectbox(key="period_filter").select(period).run()
        app.selectbox(key="platform_filter").select("Android").run()
        for page in PAGES:
            navigate(app, page)
            assert app.selectbox(key="platform_filter").value == "Android"
    navigate(app, "Segment explorer")
    assert app.selectbox(key="segment_dimension").options == ["Platform", "Player status"]
    app.selectbox(key="segment_dimension").select("Player status").run()
    assert_loaded(app, "player status")
    assert not any("retention" in str(c).lower() for c in app.dataframe[0].value.columns)
    navigate(app, "Friction detector")
    text = rendered_text(app)
    assert "Example 1 of" in text
    next(b for b in app.button if b.label == "Next example").click().run()
    assert "Example 2 of" in rendered_text(app)
    for behavior in app.selectbox(key="example_behavior").options[1:]:
        app.selectbox(key="example_behavior").select(behavior).run()
        assert_loaded(app, behavior)
        assert "Example 1 of" in rendered_text(app)
    app.radio(key="example_outcome").set_value("Completed").run()
    assert_loaded(app, "completed example")
    next(b for b in app.button if b.label == "Reset filters").click().run()
    assert app.selectbox(key="platform_filter").value == "All platforms"
    assert app.selectbox(key="period_filter").value == "Post-release"

def test_stale_options_are_removed_and_funnel_rates_use_sessions():
    app = AppTest.from_file(str(APP), default_timeout=180)
    app.session_state["period_filter"] = "Experiment"
    app.session_state["page"] = "A/B test lab"
    app.session_state["status_filter"] = "returning"
    app.run()
    assert_loaded(app, "migrated state")
    assert app.selectbox(key="period_filter").value == "Post-release"
    assert app.radio(key="page").value == "Executive overview"
    navigate(app, "Funnel analysis")
    assert [r.label for r in app.radio] == ["Workspace"]
    table = app.dataframe[0].value
    assert "Users" not in table
    for i in range(1, len(table)):
        assert table.iloc[i]["Step conversion"] / 100 == pytest.approx(table.iloc[i]["Sessions"] / table.iloc[i-1]["Sessions"])

def test_acquisition_retention_exposes_horizon_denominators():
    app = AppTest.from_file(str(APP), default_timeout=180).run()
    navigate(app, "Cohorts & retention")
    assert [r.label for r in app.radio] == ["Workspace"]
    table = app.dataframe[0].value
    assert pd.to_datetime(table.anchor_start).is_monotonic_increasing
    assert pd.to_datetime(table.anchor_start).ge(pd.Timestamp("2025-08-15")).all()
    assert (table.d30_eligible < table.cohort_size).any()
    assert table.loc[table.d30_eligible.eq(0), "d30"].isna().all()
    assert "Follow-up ends 14 Sep 2025" in rendered_text(app)
    assert "not describe the full selected acquisition period" in rendered_text(app)

@pytest.mark.parametrize("null_downstream_rates", [False, True])
def test_funnel_renderer_handles_terminal_drop_and_unestimable_loss(null_downstream_rates) -> None:
    """First case is a real terminal drop; second hardens a malformed result.

    A valid funnel with entrants and no downstream events has one 0% step,
    followed by unavailable 0/0 steps. An all-null downstream rate vector is
    not produced by that valid path and is tested only as a defensive boundary.
    """
    rates = [1.0, None if null_downstream_rates else 0.0, None, None, None, None]
    script = f'''
import pandas as pd
from sportsbook_lab.analytics import Filters, FUNNEL_STEPS
from sportsbook_lab import pages
class Fixture:
    def funnel(self, filters):
        frame = pd.DataFrame({{"step": list(FUNNEL_STEPS), "users": [1,0,0,0,0,0], "sessions": [1,0,0,0,0,0]}})
        for unit in ("user", "session"):
            frame[unit + "_step_conversion"] = {rates!r}
            frame[unit + "_total_conversion"] = [1.,0.,0.,0.,0.,0.]
        return frame
pages.funnel(Fixture(), Filters(period="Post-release"))
'''
    app = AppTest.from_string(script, default_timeout=30).run()
    assert_loaded(app, "Terminal funnel loss")
    text = rendered_text(app)
    if null_downstream_rates:
        assert "No subsequent step" in text
    else:
        assert "100.0%" in text and "Market selected" in text

@pytest.mark.parametrize("renderer", ["overview", "funnel", "segments", "friction", "cohorts"])
def test_pages_explain_empty_selections(renderer):
    script = f'''
import pandas as pd
from sportsbook_lab.analytics import Filters
from sportsbook_lab import pages
class Empty:
    def filtered_sessions(self, *args, **kwargs): return pd.DataFrame()
    def funnel(self, *args, **kwargs): return pd.DataFrame()
    def friction(self, *args, **kwargs): return pd.DataFrame()
    def retention(self, *args, **kwargs): return pd.DataFrame()
pages.{renderer}(Empty(), Filters(period="Post-release"))
'''
    app = AppTest.from_string(script, default_timeout=30).run()
    assert_loaded(app, "empty " + renderer)
    assert len(app.info) > 0
    assert len(app.get("plotly_chart")) == 0


def test_platform_labels_match_in_chart_table_and_export(monkeypatch):
    from sportsbook_lab import ui
    exports = {}
    original_download = ui.download
    def capture_download(frame, filename, *args, **kwargs):
        exports[filename] = frame.copy()
        return original_download(frame, filename, *args, **kwargs)
    monkeypatch.setattr(ui, "download", capture_download)
    app = AppTest.from_file(str(APP), default_timeout=180).run()
    for platform in ("Android", "iOS", "Mobile Web", "Desktop Web"):
        app.selectbox(key="platform_filter").select(platform).run()
        assert_loaded(app, platform)
        chart = json.loads(app.get("plotly_chart")[0].proto.spec)
        assert chart["layout"]["showlegend"] is True
        assert [trace["name"] for trace in chart["data"]] == [platform]
        assert f"<extra>{platform}</extra>" in chart["data"][0]["hovertemplate"]
        table = app.dataframe[0].value
        export = exports["release_comparison.csv"]
        assert table.group.tolist() == export.group.tolist() == [platform]
        for count in ("pre_betslip_sessions", "post_betslip_sessions"):
            assert table[count].tolist() == export[count].tolist()
        assert f"{platform} · Odds changes:" in rendered_text(app)
    app.selectbox(key="platform_filter").select("All platforms").run()
    chart = json.loads(app.get("plotly_chart")[0].proto.spec)
    assert [trace["name"] for trace in chart["data"]] == ["Mobile", "Desktop"]
    assert exports["release_comparison.csv"].group.tolist() == ["All", "Mobile", "Desktop"]
    assert "All platforms · Odds changes:" in rendered_text(app)


def test_segment_explanation_matches_the_selected_dimension():
    app = AppTest.from_file(str(APP), default_timeout=180).run()
    navigate(app, "Segment explorer")
    assert "Each player has one fixed platform" in rendered_text(app)
    assert "Platform groups do not overlap" in rendered_text(app)
    app.selectbox(key="segment_dimension").select("Player status").run()
    assert_loaded(app, "status explanation")
    assert "A player can appear in both status groups" in rendered_text(app)
    assert "Each player has one fixed platform" not in rendered_text(app)
