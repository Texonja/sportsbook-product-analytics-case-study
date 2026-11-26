"""Example event contract: the input to dependable product analytics.

This is a proposed first-party tracking plan, not an integration with an
operator, analytics vendor, payment processor, or session-replay product.
"""

INSTRUMENTATION_INTRO = (
    "A tracking plan defines when an event fires, which parameters it carries, "
    "and how it is validated. Stable event meanings and session identifiers let "
    "the same raw data support funnels, friction analysis, retention, and "
    "experiments. This example describes the synthetic event contract used in "
    "this application."
)

SHARED_EVENT_CONTEXT = (
    "Every event carries event_id, user_id, session_id, timestamp (UTC), "
    "platform, device, market, acquisition_channel, new_vs_returning, "
    "player_segment, experiment_variant, and app_version. Identity and "
    "session context remain stable within a session. Event IDs are unique; "
    "timestamps are ordered; registration identifies genuine acquisition. "
    "Experiment assignment is recorded only for eligible exposed sessions. "
    "Stakes are synthetic units, not currency. No personal identifiers, "
    "payment credentials, or screen recordings are collected. Retention counts "
    "a session starting on the anchor's UTC calendar date + N; a session "
    "continuing across midnight is not a new return session."
)

# Machine-readable names match the generated event_name values exactly.
# The human-readable parameter list supplements SHARED_EVENT_CONTEXT.
TRACKING_PLAN: list[dict[str, str]] = [
    {
        "event": "registration_started",
        "trigger": "A first-time synthetic player begins registration.",
        "event_parameters": "Shared context; new_vs_returning = new",
        "purpose": "Acquisition journey entry; registration-start denominator.",
        "validation_notes": "First acquisition session only; precedes registration_completed. No duplicate registration start per user.",
    },
    {
        "event": "registration_completed",
        "trigger": "The registration flow reports successful completion.",
        "event_parameters": "Shared context; new_vs_returning = new",
        "purpose": "Registration completion; validate acquisition identity.",
        "validation_notes": "Require a preceding registration_started in the same session. This generator models completed registrations, not all acquisition attempts.",
    },
    {
        "event": "login",
        "trigger": "An existing synthetic player enters an authenticated session.",
        "event_parameters": "Shared context; new_vs_returning = returning",
        "purpose": "Returning-session entry; distinguish repeat activity.",
        "validation_notes": "Occurs after the user's acquisition session; one login per returning session. A login is not a new acquisition.",
    },
    {
        "event": "deposit_started",
        "trigger": "The player initiates a deposit attempt.",
        "event_parameters": "Shared context",
        "purpose": "Funding attempt denominator; locate funding friction.",
        "validation_notes": "Must precede deposit_completed or deposit_failed. A recovery is a new attempt with its own deposit_started. No payment credentials or real transaction data are recorded.",
    },
    {
        "event": "deposit_completed",
        "trigger": "The synthetic funding attempt succeeds.",
        "event_parameters": "Shared context",
        "purpose": "Funding completion and deposit funnel conversion.",
        "validation_notes": "Require preceding deposit_started in the same session. Count success once per modeled attempt.",
    },
    {
        "event": "deposit_failed",
        "trigger": "The synthetic funding attempt returns a failure.",
        "event_parameters": "Shared context",
        "purpose": "Funding failure; candidate friction associated with abandonment.",
        "validation_notes": "Require preceding deposit_started. Failure and completion cannot both terminate the same modeled attempt. An unmet required top-up prevents placement; a later new attempt and deposit_completed can resolve the failure. This simplified funding sequence is not a balance ledger.",
    },
    {
        "event": "sportsbook_opened",
        "trigger": "The sportsbook home becomes available in the session.",
        "event_parameters": "Shared context",
        "purpose": "Sportsbook engagement entry and browsing denominator.",
        "validation_notes": "One modeled entry per session; occurs before sport_selected. App/session context must match surrounding events.",
    },
    {
        "event": "sport_selected",
        "trigger": "The player selects a sport to browse.",
        "event_parameters": "Shared context; sport; sportsbook_category",
        "purpose": "Sport preference and navigation path analysis.",
        "validation_notes": "Sport and category must belong to the supported vocabulary; require preceding sportsbook_opened.",
    },
    {
        "event": "event_opened",
        "trigger": "The player opens an individual sporting event.",
        "event_parameters": "Shared context; sport; sportsbook_category",
        "purpose": "First step of the six-step ordered betting funnel.",
        "validation_notes": "Require prior sport_selected in the session. Deduplicate users per funnel step only after within-session ordering is established.",
    },
    {
        "event": "market_selected",
        "trigger": "The player selects a betting market on the sporting event.",
        "event_parameters": "Shared context; sport; sportsbook_category",
        "purpose": "Event-to-market progression in the betting funnel.",
        "validation_notes": "Require preceding event_opened. The country/market context field is distinct from the sporting betting market action.",
    },
    {
        "event": "selection_added",
        "trigger": "A selection is added to the current betslip.",
        "event_parameters": "Shared context; selections_count; sport; bet_type",
        "purpose": "Selection intent; market-to-selection funnel progression.",
        "validation_notes": "Require preceding market_selected; selections_count is a positive integer and describes the current slip.",
    },
    {
        "event": "betslip_opened",
        "trigger": "The populated betslip becomes visible to the player.",
        "event_parameters": "Shared context; selections_count; sport; bet_type; experiment_variant",
        "purpose": "Betslip conversion denominator and eligible experiment exposure.",
        "validation_notes": "Require preceding selection_added. One betslip episode per modeled session; experiment exposure is limited to the experiment window.",
    },
    {
        "event": "odds_changed",
        "trigger": "A price changes while the betslip is open.",
        "event_parameters": "Shared context; old_odds; new_odds; sport",
        "purpose": "Price-change friction and repeat-price-change frequency.",
        "validation_notes": "Both decimal odds must be greater than 1 and unequal; event occurs inside the open-slip interval. This session-level trace has no selection/fixture IDs or price-acceptance telemetry, so it cannot identify which selection or control caused a problem.",
    },
    {
        "event": "selection_removed",
        "trigger": "The player removes a selection from the open slip.",
        "event_parameters": "Shared context; selections_count; sport; bet_type",
        "purpose": "Betslip editing behavior; repeated-removal friction candidate.",
        "validation_notes": "Require an open betslip; selections_count is a nonnegative integer. Repeated removal means at least two events in one session.",
    },
    {
        "event": "bet_placement_started",
        "trigger": "The player submits the current betslip for placement.",
        "event_parameters": "Shared context; selections_count; sport; bet_type",
        "purpose": "Placement-attempt funnel step; distinguish intent from success.",
        "validation_notes": "Require prior betslip_opened. This event does not count as a successful bet.",
    },
    {
        "event": "bet_placed",
        "trigger": "The synthetic placement receives a successful acknowledgement.",
        "event_parameters": "Shared context; stake; selections_count; sport; bet_type; time_in_betslip",
        "purpose": "Successful-bet numerator; terminal conversion outcome.",
        "validation_notes": "Require preceding bet_placement_started; positive stake and selection count; nonnegative duration. A first-session bet needs a completed initial deposit; a failed required top-up must be followed by successful recovery. At most one bet per session; mutually exclusive with betslip_abandoned.",
    },
    {
        "event": "betslip_abandoned",
        "trigger": "An opened betslip closes without a successful bet before session end.",
        "event_parameters": "Shared context; selections_count; sport; bet_type; time_in_betslip",
        "purpose": "Abandonment numerator and friction-outcome comparison.",
        "validation_notes": "Require prior betslip_opened and no bet_placed; nonnegative duration. Here every opened slip is explicitly resolved. Production instrumentation needs a documented timeout and late-arrival policy.",
    },
    {
        "event": "session_ended",
        "trigger": "The synthetic player session terminates.",
        "event_parameters": "Shared context",
        "purpose": "Session boundary and completeness validation.",
        "validation_notes": "Exactly once as the final event; no later events in the same session. This explicit synthetic event does not imply that clients can always observe app termination reliably.",
    },
]
