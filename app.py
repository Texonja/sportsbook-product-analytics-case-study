"""Run with START_APP.bat or python -m streamlit run app.py."""
import os
from pathlib import Path
from threading import RLock

import streamlit as st

st.set_page_config(page_title="Sportsbook Product Analytics Lab", layout="wide",
                   initial_sidebar_state="expanded")
st.html('<style>[data-testid="stAppDeployButton"],#MainMenu{display:none}</style>')
with st.spinner("Preparing Sportsbook Lab — loading the dashboard…"):
    from sportsbook_lab.analytics import Analytics, Filters
    from sportsbook_lab.data import ensure_data
    from sportsbook_lab import pages, ui
    from sportsbook_lab.case_study import PERIODS

ui.style_app()


def close_workspace(workspace):
    engine, lock = workspace
    with lock:
        engine.close()


@st.cache_resource(show_spinner="Loading the dataset and preparing session metrics…",
                   on_release=close_workspace)
def load_workspace():
    # One validated dataset and connection per process. Serialise renders because
    # the engine owns a DuckDB connection and lazily caches bootstrap results.
    paths = ensure_data(rebuild=False)
    spill = Path(__file__).resolve().parent / ".tmp" / str(os.getpid())
    spill.mkdir(parents=True, exist_ok=True)
    engine = Analytics(paths["users"], paths["events"], cache_session_facts=False,
                       connection_config={"threads": 1, "memory_limit": "160MiB",
                                          "temp_directory": str(spill),
                                          "preserve_insertion_order": False})
    return engine, RLock()


def reset_filters():
    st.session_state["period_filter"] = "Post-release"
    st.session_state["platform_filter"] = "All platforms"


def controls(analytics):
    # Discard stale choices left by an older app session.
    if st.session_state.get("period_filter") not in PERIODS:
        st.session_state["period_filter"] = "Post-release"
    choices = ["All platforms"] + sorted(analytics.sessions.platform.dropna().unique().tolist())
    if st.session_state.get("platform_filter") not in choices:
        st.session_state["platform_filter"] = "All platforms"
    cols = st.columns(2)
    with cols[0]:
        period = st.selectbox("Observation period", PERIODS, key="period_filter")
    with cols[1]:
        platform = st.selectbox("Platform", choices, key="platform_filter")
    return Filters(period=period, platforms=() if platform == "All platforms" else (platform,))


def main():
    if st.session_state.get("page") not in ui.PAGES:
        st.session_state["page"] = ui.PAGES[0]
    with st.sidebar:
        st.html('<div class="brand"><div class="brand-symbol"><i></i><i></i></div>'
                '<div><div class="brand-name">SPORTSBOOK</div><div class="brand-sub">PRODUCT ANALYTICS LAB</div></div></div>'
                '<div class="nav-section">FOLLOW THE ANALYSIS</div>')
        page = st.radio("Workspace", ui.PAGES, label_visibility="collapsed", key="page")
        st.divider()
        st.html('<div class="sidebar-foot"><strong>BETSLIP V2 RELEASE</strong><br>15 August 2025<br><br>'
                '<strong>PRE-RELEASE</strong><br>18 Jul – 14 Aug<br><br>'
                '<strong>POST-RELEASE</strong><br>15 Aug – 11 Sep</div>')
        st.button("Reset filters", on_click=reset_filters, width="stretch")

    analytics, lock = load_workspace()
    with lock:
        title, description = pages.PAGE_META[page]
        ui.header(title, description, section=f"CASE STUDY · {ui.PAGES.index(page)+1} / {len(ui.PAGES)}")
        filters = controls(analytics)
        pages.RENDERERS[page](analytics, filters)
        with st.expander("Methodology"):
            st.markdown("**Conversion** = sessions with a placed bet ÷ sessions with an opened betslip. "
                        "The funnel counts ordered steps within the same session. "
                        "Retention follows new registrations only, with a separate eligible denominator for each day.")
            st.caption("Release comparisons always use the two fixed 28-day windows and the selected platform. "
                       "Retention follow-up ends on 14 September. Dates are UTC.")
            checks = analytics.quality()
            passed = int(checks.status.eq("PASS").sum())
            st.caption(f"Source data checks: {passed}/{len(checks)} passed. These checks cover the complete stored dataset.")
            if passed != len(checks):
                st.error("Source data checks failed. Review the failures before using these results.")
                ui.dataframe(checks.loc[checks.status.ne("PASS")])
            method = Path(__file__).parent / "docs" / "METHODOLOGY.md"
            if method.exists():
                st.download_button("Download methodology", method.read_bytes(),
                                   "METHODOLOGY.md", mime="text/markdown", key="methodology_download")


if __name__ == "__main__":
    main()
