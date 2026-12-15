# Salik Tracker

A revenue nowcasting system for **Salik Company PJSC** (DFM: SALIK), Dubai's toll operator. It anchors on Salik's reported quarterly figures and adds a traffic-congestion signal from TomTom. It gives bear, base and bull ranges, not point estimates.

## Architecture

```
ref/        gates.yaml, ramadan.csv, holidays.csv, reported.csv, model.yaml (human-maintained inputs)
salik/      tariffs, calendar, gates, tomtom, collector, features, dpi, reported, nowcast, backtest, site
tools/      probe_gates.py (verify gate points), migrate_legacy.py (legacy CSV to raw schema)
data/raw/   append-only daily partitions written by the collector (API fields only)
data/traffic_log.csv   legacy history, read-only
.github/workflows/     collect.yml (loop collector), probe.yml, site.yml (Pages)
```

Raw layer (API fields) feeds features (per point, day and window), then the Demand Pressure Index (DPI), then the nowcast and dashboard. Run modules from the repo root with `python -m salik.<module>`.

## Methodology

1. **Anchor and adjust.** Target quarter T is the first unreported quarter. Year-on-year growth of the last reported quarter L is applied to the same quarter a year earlier (T-4), which carries seasonality, Ramadan timing and the tariff regime. In recovery mode (last YoY negative) scenario growth is `g_last x (1 - closure)` with closures -0.5, 0.5 and 1.0 for bear, base and bull; in trend mode it is `g_last` plus or minus 6pp.
2. **Two paths.** Trips path: chargeable trips split by the last reported peak, offpeak and zero mix, then `6 x peak + 4 x offpeak`. Toll path: reported toll revenue grown directly. A gap above 2% is flagged.
3. **Total revenue** is toll plus last quarter's non-toll revenue. The full year is reported year-to-date plus the nowcast of the remaining quarters.
4. **DPI.** Minutes of congestion (speed below 70% of free flow) in the peak window, per point and day, weight-averaged across points. A window needs at least 60% slot coverage; the day needs at least 60% of the weight. Headline is Mon-Sat. DPI only produces a tilt label and never changes a number until a calibration is approved.
5. **Why speed cannot give volume.** Below capacity, speed stays near free flow whatever the traffic. TomTom's standard API has no counts.

## Setup

1. `pip install -r requirements.txt` (Python 3.11), `pytest -q`.
2. Add the repository secret `TOMTOM_API_KEY`.
3. The collector runs from the default branch (`collect.yml`, loop job with hourly git sync, within 2,300 calls a day).
4. Settings, Pages, Source = "GitHub Actions" for the dashboard (`site.yml`).

## Human maintenance

- Ramadan dates yearly (`ref/ramadan.csv`) and public holidays and events (`ref/holidays.csv`). Both are partly seeded and unverified.
- `ref/reported.csv` after every Salik release; confirm press-derived rows against investor relations.
- Gate verification: run the probe, check each point on a map, then set `verified: true`.

## Limitations

- Quarterly anchors come from press coverage and derivations; some rows are `derived`.
- TomTom segments are long (3 to 20 km) and shared between gates, so there are fewer than 20 independent signals.
- Legacy data has biased sampling and cannot give a headline DPI.
- Back-test errors are large in shock quarters (Q2-2026 base +16%). Not investment advice.
