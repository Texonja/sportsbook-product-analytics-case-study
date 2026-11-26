"""Five connected views of the release case."""
from dataclasses import replace
from html import escape
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from sportsbook_lab import ui, case_study
from sportsbook_lab.config import RELEASE_DATE, PRE_START, POST_END

PAGE_META = {
    "Executive overview": ("Executive overview", "Did betslip conversion change after the 15 August release?"),
    "Funnel analysis": ("Funnel analysis", "At which step do sessions stop progressing toward a placed bet?"),
    "Segment explorer": ("Segment explorer", "Which platforms and player groups have lower conversion?"),
    "Friction detector": ("Friction detector", "Which behaviours accompany abandonment, and what do matching sessions show?"),
    "Cohorts & retention": ("Cohorts & retention", "Do newly acquired players return on day 1, 7 or 30?"),
}
DIMENSIONS = {"Platform": "platform", "Player status": "new_vs_returning"}
PERIOD_LABELS = {"Pre-release": "18 Jul–14 Aug 2025", "Post-release": "15 Aug–11 Sep 2025"}


def _period(filters):
    st.caption(f"Selected activity · {PERIOD_LABELS[filters.period]} · " +
               (", ".join(filters.platforms) if filters.platforms else "All platforms"))


def overview(a, filters):
    frame = a.filtered_sessions(filters)
    _period(filters)
    if frame.empty:
        ui.empty()
        return
    n = int(frame.has_betslip.sum())
    bets = int((frame.has_betslip & frame.converted).sum())
    values = [
        ("Active players", ui.num(frame.user_id.nunique()), "Distinct players with a session"),
        ("Sessions", ui.num(len(frame)), "All sessions in the selected period"),
        ("Bets placed", ui.num(bets), "Completed bets in opened betslips"),
        ("Betslip conversion", ui.pct(bets / n if n else None), f"{n:,} opened betslip sessions"),
    ]
    for i, (col, value) in enumerate(zip(st.columns(4), values)):
        with col:
            ui.kpi(*value, accent=i == 3)
    st.caption("Release comparison below always compares both 28-day windows. Platform applies; Observation period controls the cards above and activity on the other pages.")
    comp = case_study.release_comparison(a, filters)
    left, right = st.columns([2, 1])
    with left:
        with st.container(border=True):
            ui.section("Betslip conversion over time", "7-day rolling conversion · Total completed bets / total opened betslips over each 7-day window")
            daily = a.daily_conversion(replace(filters, period="All activity")).copy()
            fig = go.Figure()
            for group, color in [("Mobile", ui.TEAL), ("Desktop", ui.NAVY)]:
                d = daily.loc[daily.device_group.eq(group)].copy()
                if d.empty:
                    continue
                d["date"] = pd.to_datetime(d.date)
                d = d.set_index("date").sort_index()
                d = d.reindex(pd.date_range(d.index.min(), d.index.max()))
                counts = d[["bets", "betslip_sessions"]].fillna(0).rolling(7, min_periods=1).sum()
                rate = (counts.bets / counts.betslip_sessions.replace(0, np.nan)).loc[PRE_START:POST_END]
                label = case_study.platform_scope(filters) if filters.platforms else group
                fig.add_trace(go.Scatter(x=rate.index, y=rate, name=label, mode="lines",
                    line=dict(color=color, width=2.7), hovertemplate="%{x|%d %b}<br>%{y:.1%}<extra>" + label + "</extra>"))
            fig.update_layout(showlegend=True)
            fig.add_vline(x=RELEASE_DATE.timestamp() * 1000, line_dash="dot", line_color="#B3C1C9")
            fig.add_annotation(x=RELEASE_DATE, y=1.04, yref="paper", text="15 AUG · BETSLIP V2",
                               showarrow=False, xanchor="left", font=dict(size=10))
            fig.update_yaxes(range=[0, 1])
            fig.update_xaxes(dtick=7 * 86400000, tickformat="%d %b")
            ui.plot(fig, 300, percent_y=True)
    with right:
        with st.container(border=True):
            ui.section("Where conversion changed", "Post-release minus pre-release · pp = percentage points")
            ui.comparison_rows(comp)
            st.caption("95% intervals describe uncertainty in the change. Before/after comparisons do not establish that the release caused it.")
    with st.container(border=True):
        ui.section("Evidence and next step", "Fixed release windows · Selected platform")
        ui.insights(case_study.signals(a, filters))
        st.markdown("Follow the funnel to locate the drop, compare platforms and player status, then inspect matching friction examples. Price updates are a candidate to investigate; these events do not show whether the player understood or rejected the updated price.")
    with st.expander("Comparison counts and uncertainty"):
        cols = ["group", "pre_betslip_sessions", "post_betslip_sessions", "pre_conversion", "post_conversion",
                "delta_pp", "ci_low_pp", "ci_high_pp"]
        ui.dataframe(comp[cols], percent_cols=["pre_conversion", "post_conversion"],
                     pp_cols=["delta_pp", "ci_low_pp", "ci_high_pp"])
        st.caption("1,000 player-cluster bootstrap samples retain repeated sessions and the same player's observations in both windows. Calendar effects and other confounders remain. Full definitions are in Methodology.")
        ui.download(comp, "release_comparison.csv")


def funnel(a, filters):
    _period(filters)
    data = a.funnel(filters)
    if data.empty or not data.sessions.max():
        ui.empty("No qualifying funnel entries match these filters.")
        return
    after = data.iloc[1:].dropna(subset=["session_step_conversion"])
    worst = after.loc[after.session_step_conversion.idxmin()] if len(after) else None
    cols = st.columns(3)
    with cols[0]:
        ui.kpi("Funnel entrants", ui.num(data.iloc[0].sessions), "Sessions that opened an event")
    with cols[1]:
        ui.kpi("End-to-end conversion", ui.pct(data.iloc[-1].session_total_conversion), "Sessions through all six ordered steps", True)
    with cols[2]:
        ui.kpi("Largest step loss", ui.pct(1 - worst.session_step_conversion) if worst is not None else "—",
               worst.step.replace("_", " ").capitalize() if worst is not None else "No subsequent step")
    with st.container(border=True):
        ui.section("From event discovery to a placed bet", "Sessions · Each step requires every preceding step in order within the same session")
        fig = go.Figure(go.Funnel(y=data.step.str.replace("_", " ").str.capitalize(), x=data.sessions,
            textinfo="value+percent initial", textposition="inside",
            marker=dict(color=["#CEDDFC", "#ADC9FA", "#8BB3F8", "#6797F3", "#467DEF", ui.BLUE])))
        ui.plot(fig, 350)
    display = data[["step", "sessions", "session_step_conversion", "session_total_conversion"]].rename(
        columns={"step": "Step", "sessions": "Sessions", "session_step_conversion": "Step conversion", "session_total_conversion": "Total conversion"})
    display["Step"] = display.Step.str.replace("_", " ").str.capitalize()
    ui.dataframe(display, percent_cols=["Step conversion", "Total conversion"], integer_cols=["Sessions"])
    ui.definition("Step conversion = sessions reaching this step / sessions reaching the preceding step. Total conversion uses event-opened sessions. Betslip conversion elsewhere starts at betslip opened, so its denominator is different. No previous-step sessions means the rate is unavailable.")
    ui.download(display, "ordered_funnel.csv")


def segments(a, filters):
    _period(filters)
    if st.session_state.get("segment_dimension") not in DIMENSIONS:
        st.session_state.segment_dimension = "Platform"
    label = st.selectbox("Compare by", list(DIMENSIONS), key="segment_dimension")
    frame = a.filtered_sessions(filters)
    if frame.empty:
        ui.empty()
        return
    rows = []
    for name, group in frame.groupby(DIMENSIONS[label], observed=True):
        n = int(group.has_betslip.sum())
        bets = int((group.has_betslip & group.converted).sum())
        rows.append({label: name, "Players": group.user_id.nunique(), "Sessions": len(group),
                     "Betslips": n, "Bets": bets, "Conversion": bets / n if n else None})
    data = pd.DataFrame(rows).sort_values("Conversion", ascending=False)
    with st.container(border=True):
        ui.section("Conversion by " + label.lower(), "Selected period · Counts below provide the denominator for each group")
        fig = go.Figure(go.Bar(x=data[label], y=data.Conversion, marker_color=ui.TEAL,
            customdata=data[["Bets", "Betslips"]],
            hovertemplate="%{x}<br>%{y:.1%}<br>%{customdata[0]:,} bets / %{customdata[1]:,} betslips<extra></extra>"))
        fig.update_yaxes(range=[0, 1])
        ui.plot(fig, 310, percent_y=True)
    ui.dataframe(data, percent_cols=["Conversion"], integer_cols=["Players", "Sessions", "Betslips", "Bets"])
    if label == "Platform":
        ui.definition("Each player has one fixed platform in this dataset. Platform groups do not overlap, so their Players counts sum to the distinct active-player total for the selected period. Differences between platforms do not establish a causal effect.")
    else:
        ui.definition("Player status describes the session: new is the acquisition session; returning is any later session. A player can appear in both status groups during the selected period, so their Players counts must not be added to obtain a distinct total. Differences between groups do not establish a causal effect.")
    if (data.Betslips < 100).any():
        st.warning("At least one group has fewer than 100 opened betslips. Treat its conversion as a small-sample observation.")
    ui.download(data, "segment_comparison.csv")


def _journey_examples(a, filters, behaviors):
    st.subheader("Inspect a matching session")
    behavior = st.selectbox("Behaviour in example", behaviors, key="example_behavior")
    outcome = st.radio("Example outcome", ["Abandoned", "Completed"], horizontal=True, key="example_outcome")
    sessions = case_study.example_sessions(a, filters, behavior, converted=outcome == "Completed")
    signature = (filters, behavior, outcome)
    if st.session_state.get("example_signature") != signature:
        st.session_state.example_signature = signature
        st.session_state.example_index = 0
    if sessions.empty:
        ui.empty("No sessions match this behaviour and outcome in the selected period and platform.")
        return
    index = min(st.session_state.get("example_index", 0), len(sessions) - 1)
    def move(amount):
        st.session_state.example_index = max(0, min(len(sessions) - 1, index + amount))
    left, right, _ = st.columns([1, 1, 3])
    left.button("Previous example", on_click=move, args=(-1,), disabled=index == 0)
    right.button("Next example", on_click=move, args=(1,), disabled=index == len(sessions) - 1)
    row = sessions.iloc[index]
    st.caption(f"Example {index + 1:,} of {len(sessions):,} matching sessions · Chronological order · {row.session_id} · {row.platform} · {row.session_start:%d %b %Y}")
    events = a.journey(row.session_id)
    timeline = []
    for event in events.itertuples():
        details = [f"+{event.seconds_since_previous:g}s since previous event"]
        for key in ("old_odds", "new_odds", "time_in_betslip", "selections_count"):
            value = getattr(event, key, None)
            if value is not None and pd.notna(value):
                details.append(f"{key}: {value}")
        timeline.append('<div class="timeline-item"><div class="timeline-time">' +
                        f'{event.timestamp:%H:%M:%S}</div><div class="timeline-event"><div class="timeline-name">' +
                        escape(event.event_name.replace("_", " ")) + '</div><div class="timeline-params">' +
                        escape(" · ".join(details)) + '</div></div></div>')
    with st.container(border=True):
        st.html("".join(timeline))
    st.caption("This event sequence illustrates the selected behaviour. One example cannot establish the cause of abandonment or represent every player.")
    with st.expander("Raw events for this example"):
        ui.dataframe(events)
        ui.download(events, "example_session.csv")


def friction(a, filters):
    _period(filters)
    data = a.friction(filters)
    if data.empty or not data.abandoned_total.max() or not data.completed_total.max():
        ui.empty("This comparison needs both abandoned and completed betslips.")
        return
    cols = st.columns(2)
    with cols[0]:
        ui.kpi("Abandoned betslips", ui.num(data.iloc[0].abandoned_total), "Opened betslips ending without a bet")
    with cols[1]:
        ui.kpi("Completed betslips", ui.num(data.iloc[0].completed_total), "Opened betslips ending with a placed bet", True)
    with st.container(border=True):
        ui.section("Which behaviours appear more often?", "Share of abandoned versus share of completed betslips · Behaviours can overlap")
        fig = go.Figure()
        for field, name, color in [("abandoned_rate", "Abandoned", ui.AMBER), ("completed_rate", "Completed", ui.TEAL)]:
            fig.add_trace(go.Bar(y=data.behavior, x=data[field], name=name, orientation="h",
                                marker_color=color, hovertemplate="%{y}<br>%{x:.1%}<extra>" + name + "</extra>"))
        fig.update_layout(barmode="group")
        fig.update_xaxes(range=[0, 1], tickformat=".0%")
        fig.update_yaxes(autorange="reversed")
        ui.plot(fig, 350)
    ui.definition("A prevalence gap means the behaviour occurs more often in one outcome group. It is not the probability that the behaviour causes abandonment. Longer sessions have more chances for price changes; long duration and removals may themselves follow difficulty.")
    counts = data[["behavior", "abandoned_with", "abandoned_total", "completed_with", "completed_total", "difference_pp"]].rename(
        columns={"behavior": "Behaviour", "abandoned_with": "Abandoned with signal", "abandoned_total": "Abandoned total",
                 "completed_with": "Completed with signal", "completed_total": "Completed total", "difference_pp": "Gap"})
    with st.expander("Counts behind the comparison"):
        ui.dataframe(counts, pp_cols=["Gap"])
        ui.download(data, "friction_associations.csv")
    _journey_examples(a, filters, ["Odds changed"] + [b for b in data.behavior if b != "Odds changed"])


def cohorts(a, filters):
    _period(filters)
    data = case_study.retention(a, filters)
    if data.empty:
        ui.empty("No newly acquired players match the selected period and platform.")
        return
    ui.definition("Acquisition retention: group players by their acquisition date, then check whether they start a session on exactly day 1, 7 or 30. Platform selects their acquisition platform; a return on any platform counts.")
    st.caption("Follow-up ends 14 Sep 2025. A player enters a day's eligible denominator only when that full return day is observed. Later acquisition dates have less follow-up.")
    for col, day in zip(st.columns(3), (1, 7, 30)):
        n, returned = int(data[f"d{day}_eligible"].sum()), int(data[f"d{day}_retained"].sum())
        with col:
            ui.kpi(f"D{day} retention", ui.pct(returned / n if n else None),
                   f"{returned:,} returned / {n:,} eligible · {int(data.cohort_size.sum()):,} acquired", day == 7)
    with st.container(border=True):
        ui.section("Weekly acquisition cohorts", "Each cell uses its own eligible denominator · Unavailable cells have no mature players")
        labels = pd.to_datetime(data.anchor_start).dt.strftime("%d %b") + "–" + pd.to_datetime(data.anchor_end).dt.strftime("%d %b")
        z = data[["d1", "d7", "d30"]].to_numpy(dtype=float)
        text = np.array([[ui.pct(v) if ui.is_number(v) else "Not mature" for v in row] for row in z])
        details = np.stack([data[[f"d{d}_retained" for d in (1, 7, 30)]].to_numpy(),
                            data[[f"d{d}_eligible" for d in (1, 7, 30)]].to_numpy()], axis=2)
        fig = go.Figure(go.Heatmap(z=z, x=["Day 1", "Day 7", "Day 30"], y=labels,
            zmin=0, zmax=1, colorscale=[[0, "#F1F5FE"], [.5, "#8BB3F8"], [1, "#245BC4"]],
            text=text, texttemplate="%{text}", customdata=details, xgap=5, ygap=5,
            hoverongaps=False, colorbar=dict(tickformat=".0%"),
            hovertemplate="%{y}<br>%{x}: %{z:.1%}<br>%{customdata[0]:,} returned / %{customdata[1]:,} eligible<extra></extra>"))
        fig.update_yaxes(autorange="reversed")
        fig.update_xaxes(side="top")
        ui.plot(fig, max(280, len(data) * 45 + 100))
    if (data.d30_eligible < data.cohort_size).any():
        st.info("D30 does not describe the full selected acquisition period: only its earliest players have enough follow-up. Do not compare it as a complete-period retention rate.")
    st.caption("Weekly rows are clipped to the selected period and split at the release date. D1, D7 and D30 measure return on separate exact days, not a funnel or cumulative return.")
    with st.expander("Counts and cohort dates"):
        ui.dataframe(data, percent_cols=["d1", "d7", "d30"])
        ui.download(data, "acquisition_retention.csv")


RENDERERS = dict(zip(ui.PAGES, (overview, funnel, segments, friction, cohorts)))
