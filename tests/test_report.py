"""The portfolio's written numerical claims must remain tied to query output."""
import json

from sportsbook_lab.analytics import Analytics
from sportsbook_lab.data import ensure_data
from sportsbook_lab.report import REPORT_DIR, build_report, report_contents, _json_value


def test_saved_report_is_recomputed_from_current_events_and_code():
    paths = ensure_data()
    engine = Analytics(paths["users"], paths["events"])
    try:
        report = build_report(engine, paths["metadata"])
    finally:
        engine.close()
    for filename, expected in report_contents(report).items():
        assert (REPORT_DIR/filename).read_text(encoding="utf-8") == expected, "Run python -m sportsbook_lab.report after analytical changes"
    machine = json.loads((REPORT_DIR/"default-results.json").read_text(encoding="utf-8"))
    assert machine["dataset_fingerprint"] == paths["metadata"]["fingerprint"]
    assert machine["counts"]["raw_events"] == paths["metadata"]["events"]


def test_missing_rates_are_json_null_not_nonstandard_nan():
    assert _json_value({"rate": float("nan"), "upper": float("inf")}) == {"rate": None, "upper": None}
