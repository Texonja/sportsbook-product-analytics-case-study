"""Behavioral and persistence invariants of the raw synthetic event model."""

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from sportsbook_lab import data
from sportsbook_lab.config import APP_VERSIONS, DATA_END, DATA_START, EXPERIMENT_END, EXPERIMENT_START


@pytest.fixture(scope="module")
def sample():
    return data.generate_data(250, seed=19)


def test_seed_reproducibility_and_real_acquisition(sample):
    users, events = sample
    repeat_users, repeat_events = data.generate_data(250, seed=19)
    pd.testing.assert_frame_equal(users, repeat_users)
    pd.testing.assert_frame_equal(events, repeat_events)
    first_observed = events.groupby("user_id", observed=True)["timestamp"].min()
    assert users.set_index("user_id")["acquired_at"].sort_index().tolist() == first_observed.sort_index().tolist()
    assert events.session_id.nunique() > len(users) * 3
    assert events.timestamp.between(DATA_START, DATA_END + pd.Timedelta(days=1), inclusive="left").all()


def test_session_order_and_required_parameters(sample):
    users, events = sample
    assert events.event_id.is_unique
    assert not events[["user_id", "session_id", "timestamp", "event_name"]].isna().any().any()
    assert set(events.app_version.unique()) <= set(APP_VERSIONS)
    for _, session in events.groupby("session_id", observed=True, sort=False):
        names = session.event_name.tolist()
        assert session.timestamp.diff().dropna().gt(pd.Timedelta(0)).all()
        assert names[-1] == "session_ended"
        assert names.count("session_ended") == 1
        assert names.count("bet_placed") <= 1
        assert session.experiment_variant.nunique() == 1
        assert session.app_version.nunique() == 1
        if session.new_vs_returning.iloc[0] == "new":
            assert names[:2] == ["registration_started", "registration_completed"]
        else:
            assert names[0] == "login"
        if "betslip_opened" in names:
            terminal = "bet_placed" if "bet_placed" in names else "betslip_abandoned"
            assert names.count("bet_placed") + names.count("betslip_abandoned") == 1
            opened_at = session.loc[session.event_name == "betslip_opened", "timestamp"].iloc[0]
            terminal_row = session.loc[session.event_name == terminal].iloc[0]
            assert terminal_row.time_in_betslip == (terminal_row.timestamp - opened_at).total_seconds()
            for index, name in enumerate(names):
                if name == "odds_changed":
                    assert names.index("betslip_opened") < index < names.index(terminal)
    prices = events.loc[events.event_name == "odds_changed"]
    assert prices.old_odds.gt(1).all() and prices.new_odds.gt(1).all()
    assert prices.old_odds.ne(prices.new_odds).all()
    placed = events.loc[events.event_name == "bet_placed"]
    assert placed.stake.gt(0).all()
    assert placed.selections_count.ge(1).all()


def test_frozen_experiment_assignment_and_exposure(sample):
    users, events = sample
    assignment = users.set_index("user_id").experiment_variant.astype(str).to_dict()
    sessions = events.groupby("session_id", observed=True)
    for _, session in sessions:
        enrolled = session.experiment_variant.iloc[0] != "not enrolled"
        expected = (
            EXPERIMENT_START <= session.timestamp.min() < EXPERIMENT_END + pd.Timedelta(days=1)
            and (session.event_name == "betslip_opened").any()
        )
        assert enrolled == expected
        if enrolled:
            assert session.experiment_variant.iloc[0] == assignment[str(session.user_id.iloc[0])]


def test_context_funding_and_declared_observation(sample):
    users, events = sample
    assert events.attrs["observation_end"] == DATA_END.isoformat()
    assert users.attrs["observation_start"] == DATA_START.isoformat()
    auth = events.event_name.isin(["registration_started", "registration_completed", "login", "sportsbook_opened"])
    assert events.loc[auth, ["sport", "sportsbook_category"]].isna().all().all()
    sports = events.event_name.isin(data._SPORT_EVENTS)
    assert not events.loc[sports, ["sport", "sportsbook_category"]].isna().any().any()
    recovered_bets = 0
    for _, session in events.groupby("session_id", observed=True, sort=False):
        names = session.event_name.tolist()
        if "bet_placed" not in names:
            continue
        if session.new_vs_returning.iloc[0] == "new":
            assert "deposit_completed" in names[:names.index("bet_placed")]
        if "deposit_failed" in names:
            failure = max(i for i, name in enumerate(names) if name == "deposit_failed")
            assert "deposit_started" in names[failure + 1:names.index("bet_placed")]
            assert "deposit_completed" in names[failure + 1:names.index("bet_placed")]
            recovered_bets += 1
    assert recovered_bets > 0


def test_player_streams_are_stable_when_population_expands():
    small_users, small_events = data.generate_data(20, seed=9)
    large_users, large_events = data.generate_data(25, seed=9)
    pd.testing.assert_frame_equal(small_users, large_users.iloc[:20], check_categorical=False)
    prefix = large_events.loc[large_events.user_id.isin(small_users.user_id)].reset_index(drop=True)
    pd.testing.assert_frame_equal(small_events, prefix, check_categorical=False)


def test_treatment_does_not_perturb_activity_or_untreated_session_streams(monkeypatch):
    original = data._player_rng
    assignment = {"arm": "A"}

    def forced_assignment(seed, stream, user_index, session_index=None):
        if stream == 3:
            return SimpleNamespace(choice=lambda _: assignment["arm"])
        return original(seed, stream, user_index, session_index)

    monkeypatch.setattr(data, "_player_rng", forced_assignment)
    _, control = data.generate_data(80, seed=8)
    assignment["arm"] = "B"
    _, treatment = data.generate_data(80, seed=8)
    # Counterfactual arm changes must not consume another player's randomness,
    # shift visit dates, or alter desktop/non-experiment events.
    starts = ["registration_started", "login"]
    for field in ("session_id", "user_id", "timestamp"):
        assert control.loc[control.event_name.isin(starts), field].tolist() == treatment.loc[treatment.event_name.isin(starts), field].tolist()
    untreated_a = control.loc[(control.platform == "Desktop Web") | (control.experiment_variant == "not enrolled")]
    untreated_b = treatment.loc[(treatment.platform == "Desktop Web") | (treatment.experiment_variant == "not enrolled")]
    pd.testing.assert_frame_equal(
        untreated_a.drop(columns=["event_id", "experiment_variant"]).reset_index(drop=True),
        untreated_b.drop(columns=["event_id", "experiment_variant"]).reset_index(drop=True),
        check_categorical=False,
    )


def test_activity_has_no_retention_horizon_spikes():
    # Thousands of same-age users isolate lifecycle shape from acquisition mix,
    # censoring, and legitimate weekly seasonality. No dashboard metric is read.
    samples = np.array([
        data._activity_days(np.random.default_rng(i), 0, 40, 1, 1.0, np.ones(40), False, 100)
        for i in range(5000)
    ])
    rates = samples.mean(axis=0)
    assert abs(rates[7] - np.mean(rates[[6, 8]])) < 0.025
    assert abs(rates[30] - np.mean(rates[[29, 31]])) < 0.025
    assert abs(rates[1] - rates[2]) < 0.035
    assert (samples.sum(axis=1) > 3).mean() > 0.5


def test_timing_has_local_evenings_and_weekend_afternoons():
    rng = np.random.default_rng(7)
    weekday = pd.Timestamp("2025-07-01")
    weekend = pd.Timestamp("2025-07-05")
    # London is UTC+1 on these dates; hour conversion is explicit and independent
    # of the generator's mixture implementation.
    weekday_hours = np.array([(data._session_start_seconds(rng, 1, "United Kingdom", weekday)[0] / 3600 + 1) % 24 for _ in range(1500)])
    weekend_hours = np.array([(data._session_start_seconds(rng, 1, "United Kingdom", weekend)[0] / 3600 + 1) % 24 for _ in range(1500)])
    assert (weekday_hours >= 17).mean() > 0.45
    assert ((weekend_hours >= 12) & (weekend_hours < 17)).mean() > ((weekday_hours >= 12) & (weekday_hours < 17)).mean() + 0.04
    for _ in range(50):
        first, second = data._session_start_seconds(rng, 2, "Brazil", weekend)
        assert second - first >= 1800
        assert 0 <= first < second < 23.5 * 3600


def test_concurrent_cache_requests_generate_once(tmp_path, monkeypatch):
    original = data.generate_data
    calls = []

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(data, "generate_data", counted)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: data.ensure_data(tmp_path, 15, 6), range(3)))
    assert len(calls) == 1
    assert all(result["metadata"] == results[0]["metadata"] for result in results)


def test_read_only_cache_check_never_creates_or_repairs_files(tmp_path):
    missing = tmp_path / "missing"
    with pytest.raises(ValueError, match="rebuild"):
        data.ensure_data(missing, 15, 6, rebuild=False)
    assert not missing.exists()
    created = data.ensure_data(tmp_path, 15, 6)
    assert data.ensure_data(tmp_path, 15, 6, rebuild=False)["metadata"] == created["metadata"]
    created["events"].write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="rebuild"):
        data.ensure_data(tmp_path, 15, 6, rebuild=False)
    assert created["events"].read_bytes() == b"corrupt"


def test_cache_rejects_corrupted_declared_coverage(tmp_path):
    data.ensure_data(tmp_path, 15, 6)
    manifest_path = tmp_path / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["configuration"]["data_end"] = "2026-10-31T00:00:00"
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="rebuild"):
        data.ensure_data(tmp_path, 15, 6, rebuild=False)


def test_cache_validates_configuration_and_content(tmp_path, monkeypatch):
    first = data.ensure_data(tmp_path, n_players=30, seed=4)
    original_generate = data.generate_data

    def forbidden_generate(*args, **kwargs):
        raise AssertionError("Validated cache should be reused")

    monkeypatch.setattr(data, "generate_data", forbidden_generate)
    second = data.ensure_data(tmp_path, n_players=30, seed=4)
    assert first["metadata"] == second["metadata"]
    monkeypatch.setattr(data, "generate_data", original_generate)
    changed = data.ensure_data(tmp_path, n_players=31, seed=4)
    assert changed["metadata"]["fingerprint"] != first["metadata"]["fingerprint"]
    assert len(pd.read_parquet(changed["users"])) == 31
    # Preserve file size and Parquet footer: this specifically exercises hashes,
    # rather than passing a corruption test using a missing/shortened file alone.
    damaged = bytearray(changed["events"].read_bytes())
    damaged[len(damaged) // 2] ^= 1
    changed["events"].write_bytes(damaged)
    repaired = data.ensure_data(tmp_path, n_players=31, seed=4)
    assert len(pd.read_parquet(repaired["events"])) == repaired["metadata"]["events"]
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert manifest["schema_version"] == data.SCHEMA_VERSION
    assert manifest["synthetic"] is True
    assert manifest["configuration"]["generator_sha256"]
    reseeded = data.ensure_data(tmp_path, n_players=31, seed=5)
    assert reseeded["metadata"]["fingerprint"] != repaired["metadata"]["fingerprint"]
    (tmp_path / "manifest.json").write_text("[]")
    restored_manifest = data.ensure_data(tmp_path, n_players=31, seed=5)
    assert restored_manifest["metadata"] == reseeded["metadata"]


@pytest.mark.parametrize("n_players,seed", [(0, 42), (-1, 42), (2.5, 42), (True, 42), (5, -1), (5, True)])
def test_invalid_generation_configuration(n_players, seed):
    with pytest.raises(ValueError):
        data.generate_data(n_players, seed)
