"""Shared calendar, dimensions, and reproducible synthetic-data settings.

All timestamps are naive UTC. Date boundaries denote inclusive calendar dates.
"""

import pandas as pd

SEED = 42
N_PLAYERS = 20_000
DATA_START = pd.Timestamp("2025-06-01")
DATA_END = pd.Timestamp("2025-10-31")
RELEASE_DATE = pd.Timestamp("2025-08-15")
PRE_START = pd.Timestamp("2025-07-18")
PRE_END = pd.Timestamp("2025-08-14")
POST_START = pd.Timestamp("2025-08-15")
POST_END = pd.Timestamp("2025-09-11")
EXPERIMENT_START = pd.Timestamp("2025-09-15")
EXPERIMENT_END = pd.Timestamp("2025-10-12")

PLATFORMS = ("Android", "iOS", "Desktop Web", "Mobile Web")
APP_VERSIONS = ("1.8.0", "2.0.0", "2.1.0", "web-1.8", "web-2.0", "web-2.1")
MARKETS = ("United Kingdom", "Germany", "Spain", "Brazil", "Canada")
ACQUISITION_CHANNELS = ("Organic search", "Direct", "Paid search", "Affiliate", "Referral")
# Assigned simulation personas, not labels inferred from observed user histories.
PLAYER_SEGMENTS = ("casual", "regular", "high-frequency", "occasional")
EVENT_NAMES = (
    "registration_started", "registration_completed", "login", "deposit_started",
    "deposit_completed", "sportsbook_opened", "sport_selected", "event_opened",
    "market_selected", "selection_added", "betslip_opened", "odds_changed",
    "selection_removed", "bet_placement_started", "bet_placed", "deposit_failed",
    "betslip_abandoned", "session_ended",
)
