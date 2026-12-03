# Sportsbook Product Analytics Case Study

A sportsbook product analytics case study on synthetic data examines the impact of a betslip release on conversion through an ordered session funnel, a friction detector and acquisition cohort retention.

**Live demo:** https://LIVE-DEMO-URL (no installation needed).

![Executive overview with conversion by device](docs/screenshots/overview.png)
![Session progression from event opened to bet placed](docs/screenshots/funnel.png)
![Friction behaviours in abandoned and completed betslips](docs/screenshots/friction.png)

## Why synthetic data, and what this proves

The generator plants a known effect. After the release, odds changes become more common on mobile and more mobile betslips end without a bet. The analytical task is to recover the size of the change from recorded events, identify where it occurs and describe the limits of that evidence.

The opening metric uses sessions with a completed bet as a share of sessions that opened a betslip. The funnel starts earlier, when a player opens a sporting event. Its end-to-end rate answers a different question because its denominator includes sessions that never reached the betslip.

| Population | Change in betslip conversion | 95% change interval |
| --- | ---: | --- |
| All | -14.37 pp | -15.34 pp to -13.50 pp |
| Mobile | -19.58 pp | -20.68 pp to -18.56 pp |
| Desktop | +1.10 pp | -0.61 pp to +2.71 pp |

Changes are in percentage points across equal 28-day windows. The 95% percentile intervals use 1,000 player-cluster bootstrap replicates. Each draw keeps a player's sessions together across both windows. The mobile decline is visible in the data, while the desktop interval includes zero. The comparison cannot disentangle the release from other changes over time.

On mobile after release, odds changes occurred in 68.1% of abandoned betslips and 34.6% of completed betslips. Friction detector lets the reader inspect matching event timelines. Longer sessions have more opportunities for a price change. Whether players noticed or understood the updated price would require additional instrumentation. The retention page follows new registrations and shows how many players had enough follow-up to qualify for each return day.

## Reproducibility

Seed 42 produces 20,000 players, 140,497 sessions and 1,492,739 raw events. Both Parquet files ship with the project. Their byte counts and SHA-256 hashes are recorded in the [data manifest](data/manifest.json). The dataset fingerprint is `35b389d4441d8ffde3efadbdf887ef2ea715a162a182c2df754ac5e1910ab88c`.

Run `python -m sportsbook_lab.report --check` from the repository root to validate the data and recompute the saved findings. The default report records **32/32 quality checks passed**, covering event identity, sequence, outcomes and other source constraints.

## Run locally

**Windows ZIP.** Download the portable ZIP from [Releases](https://github.com/Texonja/sportsbook-product-analytics-case-study/releases/tag/v1.1), extract it and double-click `START_APP.bat`. Keep the application window open while using the dashboard.

**From source.** Use Python 3.12 in a virtual environment. From the repository root, run:

```sh
pip install -r requirements.txt
streamlit run app.py
```

For Streamlit Community Cloud, select this repository, the branch containing the source, `app.py` as the entry point and Python 3.12 in Advanced settings.

Read the [methodology](docs/METHODOLOGY.md) for metric definitions and the [calculated findings](reports/default-findings.md) for counts, uncertainty intervals and follow-up limits.

## License
MIT, see [LICENSE](LICENSE).
