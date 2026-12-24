# Salik Tracker

Answers one question for **Salik Company PJSC** (DFM: SALIK), Dubai's toll operator: **is traffic rising or falling this quarter?** It uses TomTom speeds, and keeps a revenue nowcast anchored on Salik's reported quarters (bear, base and bull ranges, not point estimates).

## The call

* **Rising, Flat, Falling or Not enough data**, this quarter against the last, at the top of the dashboard.
* Like for like: same point, same hour, weekdays 16:00-20:00, normal weeks only (no school break, public holiday or Ramadan).
* Measure: share of readings below 70% of free-flow speed. Rising needs that share up 3 points or more with speed down; Falling the reverse. At least 10 evenings in each quarter.
* Two series, never mixed: the 20 gate points (`data/raw/`), and the old 8 points (`data/old8/` plus the April to December 2026 log). The gate points answer once they have both quarters, which is Q2-2027 at the earliest.
* Each quarter's call is saved in `data/calls.csv` and scored against Salik's reported paid trips (within 2% is Flat).

## Collection schedule (Dubai time, `salik/schedule.py`)

| | Peak (06-10, 16-20; Ramadan 09-17) | Rest of 06-22 |
|---|---|---|
| Working day, busy gates (Al Barsha, Al Safa, Al Mamzar, Al Garhoud, Business Bay) | every 15 min | every 30 min |
| Working day, Al Maktoum, Jebel Ali, Airport Tunnel | every 30 min | hourly |
| Weekend or public holiday, all gates | hourly | hourly |
| Old 8 points, working days | every 30 min, 16-20 | none |

About 15,000 calls a month against TomTom's free 20,000. Retries count. No run starts from 19,000, and no call is made at 20,000, until the month resets. Each run queues the next one.

## Architecture

```
ref/        gates.yaml, old_points.yaml, ramadan.csv, holidays.csv, school_breaks.csv, reported.csv, model.yaml
salik/      tariffs, calendar, gates, schedule, tomtom, collector, verdict, reported, nowcast, backtest, site
            (features and dpi: the earlier congestion index, no longer on the dashboard)
tools/      probe_gates.py (verify gate points), migrate_legacy.py (legacy CSV to raw schema)
data/raw/   append-only daily partitions for the 20 gate points (API fields only)
data/old8/  the same for the old 8 points
data/calls.csv   the saved quarterly calls
data/traffic_log.csv   legacy history, read-only
.github/workflows/     collect.yml (loop collector), probe.yml, site.yml (Pages)
```

The raw layer feeds the call (`salik.verdict`) and the dashboard; the nowcast runs on reported figures only. Run modules from the repo root with `python -m salik.<module>`.

## Methodology

1. **Anchor and adjust.** Target quarter T is the first unreported quarter. Year-on-year growth of the last reported quarter L is applied to the same quarter a year earlier (T-4), which carries seasonality, Ramadan timing and the tariff regime. In recovery mode (last YoY negative) scenario growth is `g_last x (1 - closure)` with closures -0.5, 0.5 and 1.0 for bear, base and bull; in trend mode it is `g_last` plus or minus 6pp.
2. **Two paths.** Trips path: chargeable trips split by the last reported peak, offpeak and zero mix, then `6 x peak + 4 x offpeak`. Toll path: reported toll revenue grown directly. A gap above 2% is flagged.
3. **Total revenue** is toll plus last quarter's non-toll revenue. The full year is reported year-to-date plus the nowcast of the remaining quarters.
4. **The traffic call never changes a revenue number.**
5. **Why speed cannot give volume.** Below capacity, speed stays near free flow whatever the traffic. TomTom's standard API has no counts.

## Setup

1. `pip install -r requirements.txt` (Python 3.11), `pytest -q`.
2. Add the repository secret `TOMTOM_API_KEY`.
3. The collector runs from the default branch (`collect.yml`, loop job with hourly git sync, within the monthly cap).
4. Settings, Pages, Source = "GitHub Actions" for the dashboard (`site.yml`).

## Human maintenance

- Ramadan (`ref/ramadan.csv`), public holidays (`ref/holidays.csv`) and school breaks (`ref/school_breaks.csv`). Confirm the 2027 estimates when announced; add 2027-28 school dates.
- `ref/reported.csv` after every Salik release, from the release itself. Weights in `ref/gates.yaml` and `ref/old_points.yaml` are Q3-2026 paid trips by gate.
- Gate verification: run the probe, check each point on a map, then set `verified: true`.

## Limitations

- TomTom segments are long (3 to 20 km) and shared between gates, so there are fewer than 20 independent signals.
- The old 8 points sit near the gates, not on the gantries, and their April to December history is thin (about one reading an evening, none on November weekday evenings).
- Back-test errors are large in shock quarters (Q2-2026 base +16%). Not investment advice.
