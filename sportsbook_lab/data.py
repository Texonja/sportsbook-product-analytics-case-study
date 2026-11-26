"""Generate reproducible, entirely synthetic sportsbook behavior.

The incident and experiment alter individual event-generating probabilities;
dashboards must derive every result from those events. No real operator data,
currency, identities, network services, or real-money transactions are used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import config
from .config import (
    ACQUISITION_CHANNELS, APP_VERSIONS, DATA_END, DATA_START, EXPERIMENT_END,
    EXPERIMENT_START, MARKETS, N_PLAYERS, PLATFORMS, PLAYER_SEGMENTS,
    RELEASE_DATE, SEED,
)

SCHEMA_VERSION = "4.0.0"
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
_GENERATION_LOCK = threading.RLock()
USER_COLUMNS = [
    "user_id", "acquired_at", "platform", "market", "acquisition_channel",
    "player_segment", "experiment_variant",
]
EVENT_COLUMNS = [
    "event_id", "user_id", "session_id", "timestamp", "event_name", "platform",
    "market", "acquisition_channel", "new_vs_returning", "player_segment",
    "experiment_variant", "app_version", "sport", "sportsbook_category", "stake",
    "selections_count", "old_odds", "new_odds", "device", "bet_type",
    "time_in_betslip",
]
_SECONDS_PER_DAY = 86_400
_SPORT_EVENTS = frozenset({
    "sport_selected", "event_opened", "market_selected", "selection_added",
    "betslip_opened", "odds_changed", "selection_removed", "bet_placement_started",
    "bet_placed", "betslip_abandoned",
})
_DAILY_RATES = (0.033, 0.072, 0.135, 0.048)
_DORMANCY_RATES = (0.007, 0.004, 0.0015, 0.006)
_REACTIVATION_RATES = (0.009, 0.018, 0.036, 0.014)
_SPORT_WEEKDAYS = {
    "Football": (0.73, 0.85, 1.00, 0.88, 1.06, 1.39, 1.24),
    "Basketball": (0.91, 1.01, 1.02, 1.04, 0.99, 1.04, 0.99),
    "Tennis": (1.00, 1.00, 1.02, 1.02, 1.00, 1.00, 0.96),
    "Ice hockey": (0.88, 1.04, 1.02, 1.07, 0.96, 1.08, 0.95),
    "Other": (0.90, 0.95, 0.95, 1.00, 1.05, 1.10, 1.05),
}


def _validate_parameters(n_players: int, seed: int) -> None:
    if isinstance(n_players, bool) or not isinstance(n_players, int) or n_players < 1:
        raise ValueError("n_players must be a positive integer")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be a nonnegative integer")


def _version(day: int, release_day: int, experiment_day: int, platform: str) -> str:
    # Both arms share a binary/app version: the experiment uses a feature flag.
    era = 0 if day < release_day else (1 if day < experiment_day else 2)
    return APP_VERSIONS[era + (3 if "Web" in platform else 0)]


def _player_rng(seed: int, stream: int, user_index: int, session_index: int | None = None):
    """Stable keyed streams: treatment outcomes cannot alter later players/days."""
    key = (stream, user_index) if session_index is None else (stream, user_index, session_index)
    return np.random.default_rng(np.random.SeedSequence(seed, spawn_key=key))


def _activity_days(rng, acquired_day, day_count, segment_id, propensity, traffic, mobile, adoption_day):
    """A daily activity/dormancy process with no privileged retention horizons.

    Novelty decays exponentially with account age; recent visits briefly raise
    revisit propensity. Dormancy becomes more likely with prolonged inactivity,
    while every dormant day has a nonzero reactivation chance. Release affects
    all mobile return days after adoption, never a specific D1/D7/D30 metric.
    """
    active = np.zeros(day_count, dtype=bool)
    active[acquired_day] = True
    dormant = False
    last_active = acquired_day
    for day in range(acquired_day + 1, day_count):
        age = day - acquired_day
        idle_days = day - last_active
        affected = mobile and day >= adoption_day
        if dormant:
            chance = _REACTIVATION_RATES[segment_id] * propensity * traffic[day]
            chance *= 0.91 if affected else 1.0
            if rng.random() < min(chance, 0.6):
                active[day], dormant, last_active = True, False, day
            continue
        churn = _DORMANCY_RATES[segment_id] * min(2.0, 0.7 + idle_days / 18)
        churn *= 1.20 if affected else 1.0
        if rng.random() < churn:
            dormant = True
            continue
        novelty = 0.075 * np.exp(-age / 10.0)
        recency = 0.055 * np.exp(-idle_days / 3.0)
        chance = (_DAILY_RATES[segment_id] + novelty + recency) * propensity * traffic[day]
        if affected:
            chance *= 0.86 if segment_id == 2 else 0.90
        if rng.random() < min(chance, 0.72):
            active[day], last_active = True, day
    return active


def _session_start_seconds(rng, visit_count: int, market: str, date: pd.Timestamp) -> list[int]:
    """Sample local evenings/afternoons and convert to the UTC observation day.

    Market time zones are representative templates, not precise user locations.
    A 30-minute minimum gap bounds two daily sessions without overlap; sessions
    start before 23:30 UTC so their full traces fit the observed calendar date.
    """
    zones = {"United Kingdom": "Europe/London", "Germany": "Europe/Berlin",
             "Spain": "Europe/Madrid", "Brazil": "America/Sao_Paulo", "Canada": "America/Toronto"}
    offset = int(date.tz_localize("UTC").tz_convert(zones[market]).utcoffset().total_seconds())
    weekend = date.dayofweek >= 5
    weights = (0.05, 0.10, 0.35, 0.50) if weekend else (0.05, 0.12, 0.23, 0.60)
    starts: list[int] = []
    while len(starts) < visit_count:
        component = int(rng.choice(4, p=weights))
        local_hour = float(rng.normal((2.5, 10.5, 15.0, 20.5)[component], (1.5, 1.2, 1.7, 1.55)[component])) % 24
        second = int((local_hour * 3600 - offset) % _SECONDS_PER_DAY)
        if second >= 23.5 * 3600 or any(abs(second - prior) < 1800 for prior in starts):
            continue
        starts.append(second)
    return sorted(starts)


def generate_data(n_players: int = N_PLAYERS, seed: int = SEED) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return users and raw events for a bounded, deterministic observation window.

    Users' first sessions define genuine acquisition. All later calendar days
    follow the same continuous novelty/recency/dormancy/reactivation process.
    Weekly seasonality varies by preferred sport. No metric-specific return
    bonuses exist. Personas are simulation inputs, not inferred classifications.

    Independent, keyed streams assign fixed A/B labels, attributes, activity,
    timing, and each session. Only betslip-exposed sessions in the experiment carry
    labels. Variant B repairs part of the mobile friction; it has no desktop
    effect. Repeated sessions are available, but analysis must use the first
    experiment exposure per player to avoid pseudo-replication.
    """
    _validate_parameters(n_players, seed)
    day_count = (DATA_END - DATA_START).days + 1
    release_day = (RELEASE_DATE - DATA_START).days
    experiment_start_day = (EXPERIMENT_START - DATA_START).days
    experiment_end_day = (EXPERIMENT_END - DATA_START).days
    weekdays = (DATA_START.dayofweek + np.arange(day_count)) % 7
    devices = {
        "Android": ("Samsung Galaxy", "Google Pixel", "Other Android"),
        "iOS": ("iPhone 14", "iPhone 15", "iPhone 16"),
        "Desktop Web": ("Windows browser", "macOS browser", "Linux browser"),
        "Mobile Web": ("Android browser", "iPhone browser", "Tablet browser"),
    }
    sports = ("Football", "Basketball", "Tennis", "Ice hockey", "Other")
    rows: list[tuple] = []
    user_rows: list[tuple] = []
    session_number = 0
    event_number = 0
    base_ns = DATA_START.value

    for user_index in range(n_players):
        attributes_rng = _player_rng(seed, 0, user_index)
        activity_rng = _player_rng(seed, 1, user_index)
        timing_rng = _player_rng(seed, 4, user_index)
        user_id = f"U{user_index + 1:06d}"
        platform = str(attributes_rng.choice(PLATFORMS, p=[0.36, 0.28, 0.23, 0.13]))
        mobile = platform != "Desktop Web"
        segment_id = int(attributes_rng.choice(4, p=[0.40, 0.34, 0.16, 0.10]))
        segment = PLAYER_SEGMENTS[segment_id]
        market = str(attributes_rng.choice(MARKETS, p=[0.29, 0.22, 0.17, 0.20, 0.12]))
        channel = str(attributes_rng.choice(ACQUISITION_CHANNELS, p=[0.30, 0.25, 0.19, 0.17, 0.09]))
        assigned_variant = str(_player_rng(seed, 3, user_index).choice(["A", "B"]))
        acquired_day = int(attributes_rng.integers(0, day_count))
        device = str(attributes_rng.choice(devices[platform]))
        preferred_sport = str(attributes_rng.choice(sports, p=[0.53, 0.19, 0.16, 0.07, 0.05]))
        traffic = np.asarray(_SPORT_WEEKDAYS[preferred_sport])[weekdays]
        native_delay = int(attributes_rng.choice([0, 1, 2, 3, 5, 8], p=[0.36, 0.24, 0.16, 0.10, 0.09, 0.05])) if platform in ("Android", "iOS") else 0
        adoption_day = release_day + native_delay
        # Mild persistent player-level activity heterogeneity within each persona.
        propensity = float(np.clip(attributes_rng.lognormal(-0.09, 0.42), 0.35, 2.4))
        active = _activity_days(activity_rng, acquired_day, day_count, segment_id, propensity,
                                traffic, mobile, adoption_day)

        first_session = True
        user_session_index = 0
        for day_value in np.flatnonzero(active):
            day = int(day_value)
            # A minority of active days have two distinct, non-overlapping visits.
            same_day_extra = timing_rng.random() < [0.04, 0.08, 0.19, 0.06][segment_id]
            visit_count = 1 + int(same_day_extra)
            visit_starts = _session_start_seconds(timing_rng, visit_count, market, DATA_START + pd.DateOffset(days=day))
            for start_second in visit_starts:
                rng = _player_rng(seed, 2, user_index, user_session_index)
                user_session_index += 1
                session_number += 1
                session_id = f"S{session_number:09d}"
                session_ns = base_ns + (day * _SECONDS_PER_DAY + start_second) * 1_000_000_000
                status = "new" if first_session else "returning"
                if first_session:
                    user_rows.append((user_id, session_ns, platform, market, channel, segment, assigned_variant))
                version = _version(day, adoption_day, experiment_start_day, platform)
                sport = preferred_sport if rng.random() < 0.68 else str(rng.choice(sports, p=[0.53, 0.19, 0.16, 0.07, 0.05]))
                category = "live" if rng.random() < (0.47 if segment_id == 2 else 0.32) else "pre-match"
                event_reached = rng.random() < 0.95
                market_reached = event_reached and rng.random() < 0.94
                selection_reached = market_reached and rng.random() < (0.88 + 0.035 * (segment_id == 2))
                has_betslip = selection_reached and rng.random() < 0.94
                experiment_active = experiment_start_day <= day <= experiment_end_day
                variant = assigned_variant if experiment_active and has_betslip else "not enrolled"
                fixed_mobile = mobile and variant == "B"
                post_mobile = mobile and day >= adoption_day
                odds_probability = (0.29 if mobile else 0.23) + 0.09 * (category == "live")
                if post_mobile:
                    odds_probability += 0.12 + 0.035 * (status == "returning") + 0.035 * (segment_id == 2)
                # The fix clarifies price acceptance; real odds still change.
                has_odds = bool(has_betslip and rng.random() < odds_probability)
                odds_count = (1 + int(rng.random() < (0.30 if post_mobile else 0.17))) if has_odds else 0
                repeat_probability = 0.025 + 0.085 * has_odds + 0.035 * post_mobile
                repeated_removal = bool(has_betslip and rng.random() < repeat_probability)
                single_removal = bool(has_betslip and not repeated_removal and rng.random() < 0.09)
                initial_deposit = bool(rng.random() < (0.65 if status == "new" else 0.12))
                # Returning users may start with historical funds; this is not
                # a balance ledger. A modeled failed deposit always concerns a
                # required top-up, so conversion requires an explicit recovery.
                required_topup = bool(has_betslip and not initial_deposit and (status == "new" or rng.random() < 0.16))
                failed_deposit = bool(required_topup and rng.random() < (0.29 if post_mobile else 0.23))
                recovered_deposit = bool(failed_deposit and rng.random() < 0.52)
                funding_ready = not failed_deposit or recovered_deposit
                initial_count = min(4, 1 + int(rng.geometric(0.67) - 1))
                initial_count = max(initial_count, 3 if repeated_removal else (2 if single_removal else 1))
                # Intent and friction generate dwell BEFORE the terminal outcome.
                # Long duration is an observed common symptom, not a label derived
                # from whether the session will eventually abandon.
                intent = float(rng.beta(4.0, 2.0))
                typical_seconds = (43 + 25 * (1 - intent) + 8 * (initial_count - 1)
                                   + (22 if fixed_mobile else 34) * has_odds
                                   + 22 * repeated_removal + 16 * required_topup + 20 * failed_deposit)
                planned_dwell = int(np.clip(rng.lognormal(np.log(typical_seconds), 0.52), 12, 480))
                probability = 0.84 + [0, 0.015, 0.035, 0.01][segment_id] - 0.055 * (status == "new")
                probability += 0.12 * (intent - 2 / 3)
                probability -= 0.13 * has_odds + 0.09 * repeated_removal + 0.12 * failed_deposit
                if post_mobile:
                    probability -= 0.045 + 0.035 * (status == "returning") + 0.05 * (segment_id == 2)
                    probability -= 0.18 * has_odds + 0.025 * (odds_count >= 2)
                if fixed_mobile:
                    probability += 0.055 + 0.035 * (status == "returning") + 0.045 * (segment_id == 2)
                    probability += 0.17 * has_odds
                converted = bool(has_betslip and funding_ready and rng.random() < np.clip(probability, 0.06, 0.96))
                cursor = 0
                betslip_second: int | None = None
                remaining_count = initial_count

                def add(name: str, *, selections: int | None = None, old: float | None = None,
                        new: float | None = None, stake: float | None = None,
                        duration: float | None = None, at: int | None = None) -> None:
                    nonlocal cursor, event_number
                    if at is not None:
                        cursor = at
                    event_number += 1
                    rows.append((event_number, user_id, session_id, session_ns + cursor * 1_000_000_000,
                                 name, platform, market, channel, status, segment, variant, version,
                                 sport if name in _SPORT_EVENTS else None,
                                 category if name in _SPORT_EVENTS else None, stake, selections, old, new, device,
                                 ("single" if selections == 1 else "accumulator") if selections is not None else None,
                                 duration))
                    cursor += int(rng.integers(2, 9))

                if first_session:
                    add("registration_started")
                    add("registration_completed", at=cursor + int(rng.integers(20, 65)))
                else:
                    add("login")
                first_session = False
                if initial_deposit:
                    add("deposit_started")
                    add("deposit_completed", at=cursor + int(rng.integers(6, 21)))
                add("sportsbook_opened")
                add("sport_selected")
                if event_reached:
                    add("event_opened")
                if market_reached:
                    add("market_selected")
                if selection_reached:
                    for count in range(1, initial_count + 1):
                        add("selection_added", selections=count)
                if has_betslip:
                    betslip_second = cursor
                    add("betslip_opened", selections=initial_count)
                    odds = float(np.round(rng.uniform(1.35, 4.5), 2))
                    for _ in range(odds_count):
                        new_odds = max(1.01, round(odds + float(rng.choice([-0.18, -0.12, -0.06, 0.07, 0.14])), 2))
                        add("odds_changed", old=odds, new=new_odds, at=cursor + int(rng.integers(3, 14)))
                        odds = new_odds
                    for _ in range(2 if repeated_removal else int(single_removal)):
                        remaining_count -= 1
                        add("selection_removed", selections=remaining_count)
                    if required_topup:
                        add("deposit_started")
                        add("deposit_failed" if failed_deposit else "deposit_completed",
                            at=cursor + int(rng.integers(8, 22)))
                        if recovered_deposit:
                            add("deposit_started", at=cursor + int(rng.integers(8, 19)))
                            add("deposit_completed", at=cursor + int(rng.integers(8, 22)))
                    if converted or rng.random() < 0.45:
                        add("bet_placement_started", selections=remaining_count)
                    terminal_second = max(betslip_second + planned_dwell, cursor + 3)
                    actual_duration = float(terminal_second - betslip_second)
                    stake = round(float(np.clip(rng.lognormal([2.2, 2.8, 3.25, 2.6][segment_id], 0.68), 1, 500)), 2) if converted else None
                    add("bet_placed" if converted else "betslip_abandoned", selections=remaining_count,
                        stake=stake, duration=actual_duration, at=terminal_second)
                add("session_ended", at=cursor + int(rng.integers(1, 10)))

    users = pd.DataFrame.from_records(user_rows, columns=USER_COLUMNS)
    users["acquired_at"] = pd.to_datetime(users["acquired_at"])
    events = pd.DataFrame.from_records(rows, columns=EVENT_COLUMNS)
    del rows
    events["timestamp"] = pd.to_datetime(events["timestamp"])
    events["event_id"] = events["event_id"].astype("uint32")
    events["selections_count"] = events["selections_count"].astype("Int8")
    for column in ("stake", "old_odds", "new_odds", "time_in_betslip"):
        # Preserve the contract even in tiny samples without a bet/price event.
        events[column] = events[column].astype("float64")
    for column in ("user_id", "session_id", "event_name", "platform", "market", "acquisition_channel",
                   "new_vs_returning", "player_segment", "experiment_variant", "app_version", "sport",
                   "sportsbook_category", "device", "bet_type"):
        events[column] = events[column].astype("category")
    for column in ("platform", "market", "acquisition_channel", "player_segment", "experiment_variant"):
        users[column] = users[column].astype("category")
    coverage = {"observation_start": DATA_START.isoformat(), "observation_end": DATA_END.isoformat()}
    users.attrs.update(coverage)
    events.attrs.update(coverage)
    return users, events


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _configuration(n_players: int, seed: int) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "n_players": n_players,
        "seed": seed,
        "data_start": DATA_START.isoformat(),
        "data_end": DATA_END.isoformat(),
        "release_date": RELEASE_DATE.isoformat(),
        "experiment_start": EXPERIMENT_START.isoformat(),
        "experiment_end": EXPERIMENT_END.isoformat(),
        "platforms": list(PLATFORMS),
        "app_versions": list(APP_VERSIONS),
        "generator_sha256": _sha256(Path(__file__)),
        "config_sha256": _sha256(Path(config.__file__)),
    }


def _cache_valid(metadata: dict, fingerprint: str, paths: dict[str, Path]) -> bool:
    if not isinstance(metadata, dict):
        return False
    if metadata.get("fingerprint") != fingerprint or metadata.get("schema_version") != SCHEMA_VERSION:
        return False
    try:
        stored_config = metadata["configuration"]
        if hashlib.sha256(json.dumps(stored_config, sort_keys=True).encode()).hexdigest() != fingerprint:
            return False
        if (metadata.get("observation_start") != stored_config["data_start"]
                or metadata.get("observation_end") != stored_config["data_end"]):
            return False
        for key, columns in (("users", USER_COLUMNS), ("events", EVENT_COLUMNS)):
            path = paths[key]
            record = metadata["files"][key]
            if not path.is_file() or path.stat().st_size != record["bytes"]:
                return False
            parquet = pq.read_metadata(path)
            if parquet.num_rows != record["rows"] or parquet.schema.names != columns:
                return False
            if _sha256(path) != record["sha256"]:
                return False
        if (metadata["players"] != stored_config["n_players"]
                or metadata["players"] != metadata["files"]["users"]["rows"]
                or metadata["events"] != metadata["files"]["events"]["rows"]):
            return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return True


def ensure_data(data_dir: str | Path | None = None, n_players: int = N_PLAYERS, seed: int = SEED,
                *, rebuild: bool = True) -> dict:
    """Reuse a code/config/schema/hash-validated Parquet cache or rebuild it.

    Threads in this process share a lock covering validation and publication.
    Files are replaced atomically and the manifest is written last. Editing the
    generator, shared configuration, seed, player count, or cached content forces
    regeneration. The returned metadata has no non-deterministic wall-clock data.
    ``rebuild=False`` validates read-only and raises for absent/stale/corrupt data.
    """
    with _GENERATION_LOCK:
        return _ensure_data(data_dir, n_players, seed, rebuild)


def _ensure_data(data_dir: str | Path | None, n_players: int, seed: int, rebuild: bool) -> dict:
    _validate_parameters(n_players, seed)
    directory = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    paths = {"users": directory / "users.parquet", "events": directory / "events.parquet"}
    manifest_path = directory / "manifest.json"
    settings = _configuration(n_players, seed)
    fingerprint = hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()
    try:
        metadata = json.loads(manifest_path.read_text(encoding="utf-8"))
        if _cache_valid(metadata, fingerprint, paths):
            return {**paths, "metadata": metadata}
    except (OSError, ValueError, TypeError):
        pass
    if not rebuild:
        raise ValueError("Synthetic data cache is missing or invalid; run python -m sportsbook_lab.data to rebuild it.")
    directory.mkdir(parents=True, exist_ok=True)
    users, events = generate_data(n_players=n_players, seed=seed)
    metadata = {
        "schema_version": SCHEMA_VERSION,
        "fingerprint": fingerprint,
        "configuration": settings,
        "synthetic": True,
        "observation_start": DATA_START.isoformat(),
        "observation_end": DATA_END.isoformat(),
        "players": len(users),
        "sessions": int(events["session_id"].nunique()),
        "events": len(events),
        "files": {},
    }
    for key, frame in (("users", users), ("events", events)):
        temporary = directory / f".{key}-{uuid4().hex}.parquet"
        try:
            frame.to_parquet(temporary, index=False, compression="zstd")
            record = {"rows": len(frame), "bytes": temporary.stat().st_size, "sha256": _sha256(temporary)}
            os.replace(temporary, paths[key])
            metadata["files"][key] = record
        finally:
            temporary.unlink(missing_ok=True)
    temporary_manifest = directory / f".manifest-{uuid4().hex}.json"
    try:
        temporary_manifest.write_text(json.dumps(metadata, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(temporary_manifest, manifest_path)
    finally:
        temporary_manifest.unlink(missing_ok=True)
    return {**paths, "metadata": metadata}


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate deterministic synthetic sportsbook Parquet data.")
    parser.add_argument("--players", type=int, default=N_PLAYERS, help="Number of synthetic players (default: 20000).")
    parser.add_argument("--seed", type=int, default=SEED, help="Random seed (default: 42).")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    args = parser.parse_args()
    result = ensure_data(args.data_dir, n_players=args.players, seed=args.seed)
    metadata = result["metadata"]
    print(f"Synthetic data ready: {metadata['players']:,} players, {metadata['sessions']:,} sessions, {metadata['events']:,} events.")
    print(f"Users: {result['users'].resolve()}")
    print(f"Events: {result['events'].resolve()}")
    print(f"Fingerprint: {metadata['fingerprint']}")


if __name__ == "__main__":
    main()
