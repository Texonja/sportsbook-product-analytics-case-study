"""Small presentation helpers. All analytical values are supplied by the query layer."""

from html import escape
import math

import pandas as pd
import streamlit as st

BLUE = "#2563EB"
TEAL = BLUE  # Existing chart helpers share the primary accent.
NAVY = "#344A70"
AMBER = "#D97706"
MUTED = "#70808D"
PALETTE = [BLUE, AMBER, "#7BA8F5", NAVY, "#A6B0BA"]

PAGES = [
    "Executive overview", "Funnel analysis", "Segment explorer",
    "Friction detector", "Cohorts & retention",
]

CSS = """
<style>
html, body, [class*="css"], .stApp {font-family:'Segoe UI',Arial,sans-serif;}
.stApp {background:#f6f8fa;}
.block-container {max-width:1480px;padding:2rem 2.5rem 3rem;}
header[data-testid="stHeader"] {background:transparent;}
#MainMenu, footer {visibility:hidden;}
[data-testid="stAppDeployButton"] {display:none;}
[data-testid="stSidebar"] {background:#14243D;border-right:0;min-width:260px;max-width:260px;}
[data-testid="stSidebarContent"] {padding-top:0.6rem;}
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] {color:#bccbd1;}
[data-testid="stSidebar"] .block-container {padding:1rem;}
[data-testid="stSidebar"] [data-testid="stRadio"] label {padding:10px 12px;border-radius:6px;width:100%;margin:2px 0;}
[data-testid="stSidebar"] [data-testid="stRadio"] label p {font-size:13px;color:#bac9cf;font-weight:500;}
[data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked) {background:#243E66;box-shadow:inset 3px 0 #F59A46;}
[data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked) p {color:#effafb;}
[data-testid="stSidebar"] [data-testid="stRadioOption"] > div > div > div:first-child {display:none;}
[data-testid="stSidebar"] [data-testid="stRadio"], [data-testid="stSidebar"] [data-testid="stRadioGroup"] {width:100%;}
[data-testid="stSidebar"] [data-testid="stRadioOption"] {width:100%!important;}
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] {gap:1px;}
[data-testid="stSidebar"] [data-testid="stButton"] button {background:#203655;color:#e3ebf8;border:1px solid #3b5478;font-size:12px;}
[data-testid="stSidebar"] hr {border-color:#30434c;margin:1.1rem 0;}
.brand {display:flex;gap:12px;align-items:center;padding:0.7rem 0 1.9rem;}
.brand-symbol {display:grid;grid-template-columns:repeat(2,8px);gap:4px;transform:skewY(-12deg);}
.brand-symbol i {width:8px;height:18px;background:#66A3FF;border-radius:1px;}
.brand-symbol i:nth-child(2) {height:27px;background:#F59A46;}
.brand-name {font-size:16px;font-weight:700;letter-spacing:1.1px;color:#f2f7f8;line-height:1.2;}
.brand-sub {font-size:9px;letter-spacing:1.6px;color:#8faab5;margin-top:5px;}
.nav-section {font-size:9px;font-weight:700;letter-spacing:1.8px;color:#8198a1;margin:0 0 12px 10px;}
.sidebar-foot {font-size:11px;line-height:1.8;color:#9bb0b9;padding:0 7px;}
.sidebar-foot strong {color:#d7e5e9;font-weight:500;}
.topline {display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:22px;}
.eyebrow {font-size:10px;letter-spacing:1.6px;font-weight:700;color:#80909b;}
.tag {display:inline-block;border-radius:4px;padding:5px 8px;background:#eaf0ff;color:#315eae;font-size:9px;letter-spacing:1px;font-weight:700;}
.page-title {font-size:30px;letter-spacing:-0.9px;line-height:1.2;font-weight:700;color:#1e333f;margin:0 0 9px;}
.page-description {font-size:13px;color:#70808b;margin:0 0 18px;line-height:1.7;}
h2 {font-size:18px!important;letter-spacing:-0.3px!important;}
h3 {font-size:15px!important;letter-spacing:-0.2px!important;}
[data-testid="stVerticalBlock"] {gap:0.8rem;}
[data-testid="stSelectbox"] label p, [data-testid="stMultiSelect"] label p {font-size:11px;font-weight:600;color:#687d89;}
[data-testid="stSelectbox"] [data-baseweb="select"] {font-size:12px;}
[data-testid="stSelectbox"] [data-baseweb="select"] > div {border-radius:5px;border-color:#e0e6eb;}
[data-testid="stMetric"] {border:1px solid #e3e9ed;border-radius:8px;background:white;padding:15px;}
.kpi {background:#fff;border:1px solid #e1e7ec;border-radius:8px;padding:17px 19px 15px;min-height:136px;}
.kpi-label {font-size:11px;color:#71818d;font-weight:500;margin-bottom:7px;}
.kpi-value {font-size:29px;line-height:1.25;letter-spacing:-1px;font-weight:600;color:#233d4b;font-variant-numeric:tabular-nums;}
.kpi-value.compact {font-size:21px;letter-spacing:-0.5px;line-height:1.7;}
.kpi-note {font-size:10px;color:#88969f;margin-top:9px;line-height:1.5;}
.kpi.accent {border-top:3px solid #F59A46;padding-top:15px;}
.kpi.accent .kpi-value {color:#2563EB;}
.section-title {font-size:14px;font-weight:600;color:#273f4c;margin:0 0 3px;}
.section-note {font-size:11px;line-height:1.6;color:#85929d;margin-bottom:7px;}
.release-note {background:#fff6ec;border:1px solid #f2dcc1;border-left:3px solid #E88935;padding:12px 16px;border-radius:5px;color:#604b36;font-size:12px;line-height:1.65;}
.release-note b {font-weight:600;color:#24434d;}
.insight {padding:13px 0;border-bottom:1px solid #edf0f3;}
.insight:last-child {border:0;}
.insight-head {display:flex;gap:10px;align-items:flex-start;}
.insight-index {font-size:10px;color:#2563EB;font-weight:700;line-height:1.8;min-width:18px;}
.insight-title {font-size:12px;font-weight:600;color:#2d4653;line-height:1.65;}
.insight-detail {font-size:11px;color:#7a8994;line-height:1.6;margin:4px 0 0 28px;}
.evidence {font-size:10px;line-height:1.5;color:#6c838f;margin:6px 0 0 28px;}
.comparison {display:flex;align-items:center;justify-content:space-between;padding:12px 0;border-bottom:1px solid #ecf0f2;font-size:12px;}
.comparison:last-child {border:0;}
.comparison-name {color:#47616e;}
.comparison-value {font-size:17px;font-weight:600;color:#24434f;letter-spacing:-0.3px;}
.negative {color:#B65D15;}
.positive {color:#2563EB;}
.neutral {color:#70808D;}
.small-note {font-size:10px;color:#8a98a1;line-height:1.7;}
.definition {font-size:11px;color:#72838e;line-height:1.8;background:#eef2f5;border-radius:5px;padding:10px 13px;margin:4px 0 8px;}
.timeline-item {display:grid;grid-template-columns:90px 1fr;gap:15px;padding:0 0 18px;}
.timeline-time {font-size:12px;font-variant-numeric:tabular-nums;color:#6f8490;text-align:right;padding-top:3px;}
.timeline-event {padding-left:22px;border-left:2px solid #dce8eb;position:relative;}
.timeline-event:before {content:'';width:8px;height:8px;border:2px solid #f6f8fa;border-radius:50%;background:#2563EB;position:absolute;left:-6px;top:6px;}
.timeline-event.outcome:before {background:#D97706;}
.timeline-name {font-size:13px;font-weight:600;color:#34515f;}
.timeline-params {font-size:11px;line-height:1.8;color:#7a8d98;margin-top:3px;}
[data-testid="stVerticalBlockBorderWrapper"] > div {border-color:#e0e7ec!important;border-radius:8px!important;}
[data-testid="stExpander"] {border-color:#e0e7ec;}
[data-testid="stExpander"] summary p {font-size:12px;}
[data-testid="stCaptionContainer"] p {font-size:11px;line-height:1.65;}
[data-testid="stDownloadButton"] button {font-size:11px;min-height:32px;}
[data-testid="stDataFrame"] {font-size:12px;}
@media(max-width:900px) {.block-container {padding:1.3rem 1rem 2rem;}.page-title{font-size:25px;}.kpi{padding:13px;min-height:114px;}.kpi-value{font-size:24px;}}
@media(max-width:640px) {.block-container {padding-top:3.5rem;}}
</style>
"""


def style_app():
    st.html(CSS)


def is_number(value):
    try:
        return value is not None and math.isfinite(float(value))
    except (ValueError, TypeError):
        return False


def pct(value, digits=1):
    return f"{value:.{digits}%}" if is_number(value) else "—"


def num(value):
    return f"{value:,.0f}" if is_number(value) else "—"


def pp(value, signed=True):
    return (f"{value:+.1f} pp" if signed else f"{value:.1f} pp") if is_number(value) else "—"


def header(title, description, section="ANALYSIS WORKSPACE"):
    st.html(f'<div class="topline"><span class="eyebrow">SPORTSBOOK &nbsp; / &nbsp; {escape(section)}</span>'
            '<span class="tag">SYNTHETIC DATA</span></div>'
            f'<h1 class="page-title">{escape(title)}</h1><p class="page-description">{escape(description)}</p>')


def section(title, note=""):
    st.html(f'<div class="section-title">{escape(title)}</div><div class="section-note">{escape(note)}</div>')


def kpi(label, value, note="", accent=False):
    st.html(f'<div class="kpi {"accent" if accent else ""}"><div class="kpi-label">{escape(label)}</div>'
            f'<div class="kpi-value {"compact" if len(str(value)) > 12 else ""}">{escape(str(value))}</div><div class="kpi-note">{escape(note)}</div></div>')


def definition(text):
    st.html(f'<div class="definition">{escape(text)}</div>')


def plot(fig, height=300, percent_y=False):
    fig.update_layout(
        height=height, margin=dict(l=4, r=12, t=15, b=12),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Segoe UI, Arial, sans-serif", size=11, color="#718491"),
        colorway=PALETTE, hoverlabel=dict(bgcolor="white",font_size=12),
        legend=dict(orientation="h", y=1.14, x=0, title_text="",font_size=10),
        xaxis=dict(showgrid=False, zeroline=False),
        yaxis=dict(gridcolor="#E7EDF1", zeroline=False),
    )
    if percent_y:
        fig.update_yaxes(tickformat=".0%")
    st.plotly_chart(fig, width="stretch", config={"displayModeBar":False,"scrollZoom":False})


def dataframe(frame, key=None, percent_cols=(), pp_cols=(), integer_cols=(), height=None):
    """Use numeric values for sorting; formatting does not alter the exported values."""
    column_config = {}
    copy = frame.copy()
    for col in percent_cols:
        if col in copy:
            copy[col] = pd.to_numeric(copy[col], errors="coerce") * 100
            column_config[col] = st.column_config.NumberColumn(col, format="%.1f%%")
    for col in pp_cols:
        if col in copy:
            column_config[col] = st.column_config.NumberColumn(col, format="%+.1f pp")
    for col in integer_cols:
        if col in copy:
            column_config[col] = st.column_config.NumberColumn(col, format="localized")
    for col in copy:
        if col in ("p_value", "p_adjusted") or col.endswith("_p_value"):
            column_config[col] = st.column_config.NumberColumn(col, format="%.3g")
    kwargs = dict(hide_index=True, width="stretch", column_config=column_config)
    if height is not None:
        kwargs["height"] = height
    if key:
        kwargs["key"] = key
    st.dataframe(copy, **kwargs)


def download(frame, filename, label="Download data as CSV"):
    st.download_button(label, frame.to_csv(index=False).encode("utf-8"), filename,
                       mime="text/csv", key=f"download_{filename}")


def empty(message="No sessions match these filters. Try another period or select All platforms."):
    st.info(message)


def comparison_rows(frame):
    rows = []
    for row in frame.itertuples():
        low, high = getattr(row,"ci_low_pp",None), getattr(row,"ci_high_pp",None)
        interval_crosses_zero = is_number(low) and is_number(high) and low <= 0 <= high
        css = "neutral" if not is_number(row.delta_pp) or interval_crosses_zero or row.delta_pp == 0 else ("negative" if row.delta_pp < 0 else "positive")
        interval = f'<br><span class="small-note">95% CI {low:+.1f} to {high:+.1f} pp</span>' if is_number(low) and is_number(high) else ''
        rows.append(f'<div class="comparison"><span class="comparison-name">{escape(row.group)}<br>'
                    f'<span class="small-note">{pct(row.pre_conversion)} → {pct(row.post_conversion)}</span></span>'
                    f'<span class="comparison-value {css}">{pp(row.delta_pp)}{interval}</span></div>')
    st.html("".join(rows))


def insights(items):
    for index, item in enumerate(items, start=1):
        st.html(f'<div class="insight"><div class="insight-head"><span class="insight-index">{index:02d}</span>'
                f'<span class="insight-title">{escape(item["title"])}</span></div>'
                f'<div class="insight-detail">{escape(item.get("detail", ""))}</div>'
                f'<div class="evidence">{escape(str(item.get("evidence", "")))}</div></div>')
