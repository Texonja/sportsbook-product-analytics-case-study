# Methodology

## Scope

The case study follows the Betslip v2 release on 15 August 2025. The pre-release window runs from 18 July through 14 August and the post-release window from 15 August through 11 September, each covering 28 days. Observation period and Platform are the two global filters. The Executive overview cards use the selected period. The release comparison always uses both windows with the same platform selection.

Web switches versions on the release date. Android and iOS users adopt the version with a delay of 0 to 8 days. The post-release calendar window therefore includes sessions from native users at different stages of adoption.

The data and generator are local. The manifest in `data/` records the seed, configuration, row counts, schema version and SHA-256 fingerprints. There is no connection to an operator, payment system, GA4, Firebase or FullStory. Generation is deterministic. The app and report calculate their results from events.

## Units and funnel

- **Active players** counts distinct `user_id` values with a session in the selection.
- **Sessions** counts distinct `session_id` values by the UTC date of session start.
- **Betslip conversion** divides sessions with both an opened betslip and a placed bet by all sessions with an opened betslip.
- **Funnel analysis** follows `event_opened → market_selected → selection_added → betslip_opened → bet_placement_started → bet_placed`. Each step requires all preceding steps in order in the same session. Repeating the initial event does not invalidate an already valid sequence.
- **Step conversion** divides sessions at a step by sessions at the previous step. **Total conversion** divides sessions at a step by sessions at the first step. An empty denominator gives an unavailable rate.
- The model allows one betslip and at most one bet per session. A production system with multiple betslips would need a `betslip_id` and separate definitions for session and betslip metrics.

Analytical tables count each `event_id` once. Quality checks also inspect duplicates in the raw data. Sessions with contradictory terminal outcomes are excluded from friction comparisons and flagged by quality checks.

## Segment explorer

Platform groups sessions by platform. Each player has one fixed platform in the model, so the groups are disjoint and their Players counts sum to the distinct active-player total for the selection. With All platforms selected, Mobile in Executive overview combines Android, iOS and Mobile Web. Desktop represents Desktop Web. Selecting one platform restricts the chart, comparison, detailed table and CSV to that population and labels each with its name.

Player status belongs to the session. A new session is the acquisition session and a returning session is a later visit. A player can occur in both status groups during the same period, so adding their Players counts can double-count people. A lower rate in a group does not establish that membership caused the difference.

## Friction detector

The comparison measures how often each behaviour appears within abandoned and completed opened betslips. The gap is the difference in those shares, expressed in percentage points.

The Odds changes finding in Executive overview labels its scope as All platforms or the selected platform. All platforms includes Desktop. The report also presents a separate comparison explicitly labelled Mobile.

- **Odds changed** requires at least one `odds_changed` event.
- **Repeated selection removal (2+)** requires at least two `selection_removed` events.
- **Multiple price changes (2+)** requires at least two `odds_changed` events.
- **Long betslip duration (>120s)** means more than 120 seconds in the betslip.
- **Deposit failure** requires at least one `deposit_failed` event.

Behaviours can overlap. Longer sessions provide more opportunities for odds to change. Duration and selection removal may themselves result from difficulty. The comparison does not isolate a cause or estimate the probability that a behaviour caused abandonment.

Session examples match the period, platform, behaviour and outcome selected on the page. Previous example and Next example navigate all matching sessions in chronological order. There is no manual selection or random sampling of examples. The timeline is an event log rather than a video or screen recording.

## Cohorts & retention

The sole basis is acquisition, using a known `acquired_at` within confirmed data coverage. The first appearance of an already registered player in an extract is not a new registration. Platform comes from the acquisition session.

D1, D7 and D30 count a new session on exactly the Nth UTC calendar day after acquisition, on any platform. A session crossing midnight does not count as a new return. These measures do not represent cumulative returns, returns at any time after day N or successive funnel steps.

Follow-up ends on 14 September 2025, before the next period with a different experimental setup. Each denominator includes only players whose entire target day falls within data coverage. Where source coverage is unknown, the latest observed event cannot establish eligibility.

The rate divides total returning players by total eligible players across cohorts. An unweighted average of cohort percentages would give a different measure. A missing D30 cell does not mean zero. Post-release D30 describes only the earliest acquisitions with enough follow-up. D1 and D30 may also describe different sets of players because their denominators differ.

Weekly cohorts split at the release date and are clipped to the selected window. The table gives actual `anchor_start` and `anchor_end` dates, `cohort_size`, and separate retained and eligible counts for each horizon.

## Uncertainty and interpretation

Release comparison is an observational pre/post comparison. Its 95% interval uses 1,000 player-level bootstrap samples. Each player's repeated sessions stay together. For players present in both periods, both sets of sessions remain together. This procedure cannot remove calendar effects, the sports schedule or unmeasured population differences.

The CSV and report also check for changes in platform mix. Pre-release weights are applied to platforms represented in both periods, with the coverage of the shared platforms reported for each period. This standardization addresses platform composition only.

Friction is exploratory. The analysis does not automatically label any behaviour a statistically significant cause. Findings should state the observation, denominator, limitation and next way to test it. The event log cannot show whether a player saw or understood the control for accepting updated odds.

## Checks and reports

Methodology in the app displays results from checks across the entire source, covering identities, duplicates, required fields, event order, terminal outcomes, selections, funding and observation boundaries. The event contract is documented in [tracking_plan.csv](tracking_plan.csv) and [tracking.py](../sportsbook_lab/tracking.py).

The [findings](../reports/default-findings.md) and [machine-readable results](../reports/default-results.json) use the same analytical functions as the dashboard. Running `python -m sportsbook_lab.report --check` compares the evidence read-only. It neither repairs data nor overwrites stale reports.

The generator and analytical module retain earlier research functions for A/B analysis and additional dimensions, covered by regression tests. These functions sit outside the dashboard menu, global filters, main findings and retention follow-up. Their results do not form part of this release analysis.

## Model limitations

The generator models simplified journeys of registered users. It does not model real balances, profit, sports outcomes, loss of tracking consent, a complete competition schedule or the reliability of production identity across devices. Structural checks and tests validate the specified calculations. Real commercial benefit would require separate evidence.
