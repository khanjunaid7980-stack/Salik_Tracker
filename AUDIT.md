# Salik Tracker: Audit and Redesign

As of 7 December 2026. Covers the code, the live data (`data/traffic_log.csv`, 15,384 rows), the dashboard (`docs/index.html`), the GitHub Actions pipeline, and the economics of Salik.

Labels used throughout:
- **[V]** verified: checked in the code, the data, GitHub's API, or a cited public source.
- **[I]** inference: my judgement, not proven.
- **[D]** derived: arithmetic on verified figures.

---

## 1. Bottom line

1. **As built, the dashboard's revenue numbers have no information value.** It shows an annualised run rate of about AED 104m [V], against FY2025 revenue of AED 3,097m [V]. The error comes from three independent faults: a misspecified flow formula, speed data that cannot identify volume, and an aggregation that is wrecked by sampling gaps.
2. **The flow formula runs backwards.** Estimated flow at the 18:00 peak (2,701 vph) is lower than at midnight (2,829 vph) [V]. More demand creates more congestion, and the model reads congestion as fewer cars.
3. **The scheduler collapsed.** GitHub ran 570 scheduled jobs in August and 90 in November [V]. 27% of recent runs started inside the 01:00-06:00 free window and exited without collecting [V]. December averages 1.4 polls a day, against 38 planned [V].
4. **Several gate coordinates appear to snap to the wrong road.** Al Barsha's free-flow speed reads 35 km/h on what should be Sheikh Zayed Road [V data, I interpretation]. Two gates (Al Safa South, Business Bay Crossing) are missing entirely [V].
5. **The fix is a change of question, not just better code.** Toll revenue is mechanically `6 x peak trips + 4 x off-peak trips` (this reproduces 9M 2026 toll revenue to within 0.02% [D]). Salik reports those trip counts every quarter. The right product is an **anchor-and-adjust nowcast**: start from reported trips, then use traffic data to judge whether the next quarter is running ahead of or behind trend. Do not try to rebuild absolute volume from speeds.
6. **Ballpark FY2026 [D/I]:** toll revenue of about AED 2.48-2.54bn and total revenue of about AED 2.88-2.94bn, which is **-5% to -7% YoY**. Management guided +4-6% before the regional crisis hit traffic. Section 6 shows the workings.

---

## 2. Salik in one page

**Business.** Salik holds an exclusive 49-year concession (July 2022 to June 2071) to run Dubai's road tolls. It operates 10 free-flow gates, charged by RFID tag and number plate. It does not own or maintain the roads. Tariffs and new gates are set by the government (RTA). Salik pays the RTA a concession fee on toll revenue, reported at 23.1% in Q3 2026 (your notes, not independently checked). The model has high margins (EBITDA about 69% in FY2025 [V]), low capex and strong operating leverage. Its main risks are policy (who sets tariffs and new gates) and macro conditions (population, tourism, regional stability).

**Revenue identity (the most important line in this document).**
```
Toll usage fees = 6 x (AED 6 trips) + 4 x (AED 4 trips)            [all ex-VAT]
9M 2026 check:  6 x 155.3m + 4 x 219.6m = AED 1,810.2m  vs reported 1,809.8m   (0.02% gap)
Q3 2026 check:  6 x 52.4m  + 4 x 73.4m  = AED 608.0m    vs reported 607.3m   (0.1% gap)
```
Toll fees are about 85% of total revenue. Fines are about 9-10%; they lag traffic and depend on enforcement. Tag fees and other income are small.

**Trip definitions.** These are not interchangeable:
- **Total trips:** every gate passage, including discounted, exempt and paired-gate repeats.
- **Chargeable trips** (Salik's term): AED 6 + AED 4 + AED 0 (free-window) trips.
- **Paying trips:** AED 6 + AED 4 only. In 9M 2026 these were about 65% of total trips [D].

**Reported history** (millions; press-reported, so confirm against Salik IR before relying on it):

| Period | Total trips | Chargeable | AED 6 | AED 4 | Toll rev (AEDm) | Total rev (AEDm) |
|---|---|---|---|---|---|---|
| Q1 2025 | 210.7 [D] | 157.9 [D] | | | 665.4 [D] | |
| Q2 2025 | 213.5 [D] | 160.4 [D] | | | 691.0 [D] | |
| Q3 2025 | 204.2 [D] | 152.2 | | | 656.7 [D] | 747.9 [D] |
| Q4 2025 | 224.3 [D] | 168.6 [D] | | | 723.3 [D] | |
| **FY 2025** | **852.7** | **639.1** | **212.2** | **365.8** | 2,736.4 [D] | **3,096.9** |
| Q1 2026 | 197.2 | 145.7 | | | 625.5 | 728.9 |
| Q2 2026 | 186.6 | 132.8 | | | 577.0 | ~681 [D] |
| Q3 2026 | 194.0 | 140.8 [D] | 52.4 [D] | 73.4 [D] | 607.3 | 705.3 |
| **9M 2026** | **577.8** | **419.3** | **155.3** | **219.6** | **1,809.8** | **2,117** |

2025 quarters are backed out from the reported 2026 YoY percentages. They reconcile exactly to the reported H1 2025 total (424.2m) and 9M 2025 chargeable trips (470.5m) [D].

**The 2026 story [V].** A regional conflict began in late February 2026. Trips fell 6.4% YoY in Q1 and 12.6% YoY in Q2 (the trough; chargeable trips -17.2%). The decline narrowed to -5.0% in Q3, and September was the busiest month since February. **The investable question for Q4 2026 and FY2026 is the pace of recovery.** That is a directional question, and it is exactly what a traffic signal can help answer.

**Key sensitivities (annualised 9M 2026) [D].**
- 1% more paying trips: about +AED 24m of toll revenue.
- 1m peak trips: AED 6m.
- 1m trips shifting from off-peak to peak: +AED 2m.

---

## 3. What the system does today

```
GitHub cron (*/30, best effort) -> collector.py -> TomTom flowSegmentData (1 point per gate, 8 gates)
   -> Greenshields "flow" -> x0.75 "chargeable" -> x tariff -> AED/hr per gate
   -> append data/traffic_log.csv -> generate_dashboard.py -> docs/index.html -> git commit -> Pages
```

**What works:**
- The end-to-end automation runs.
- The tariff table matches the variable-pricing schedule on ordinary days, using ex-VAT rates [V].
- Every row is timestamped.
- On API failure, a null row is written instead of nothing.
- The code is clean and readable.

---

## 4. Issue register

Severity key:
- **S1:** invalidates outputs.
- **S2:** materially biases outputs.
- **S3:** quality, robustness or honesty.

### A. Economics and model

| ID | Issue | Evidence | Sev | Fix | Status |
|---|---|---|---|---|---|
| A1 | The flow formula is `C*r*(2-r)`. It peaks at free flow, so an empty road reads as full. True Greenshields is `4*q_max*r*(1-r)`, which peaks at r = 0.5. The README contradicts the code. | `collector.py` `greenshields_flow`; hourly means in section 1 [V] | S1 | Remove speed-to-revenue conversion entirely (see A2). | Fixed: speed-to-revenue conversion removed. |
| A2 | Speed alone cannot identify volume. Below capacity, speed stays near free flow whether 300 or 3,000 cars pass. TomTom's standard API has no counts, and its Traffic Volume API does not list the UAE (your notes). | 42% of readings have r >= 0.999; Al Safa and Jebel Ali average 0.997 [V] | S1 | Use speed for a **congestion signal**, never for absolute volume. | Fixed: speed only feeds a congestion index and a tilt label. |
| A3 | The model targets the wrong quantity. Revenue should come from reported trips (anchor) plus a traffic signal (adjustment), not from physics. | Identity in section 2 [D] | S1 | Build the anchor-and-adjust nowcast (section 5). | Fixed: anchor-and-adjust nowcast (`salik/nowcast.py`). |
| A4 | The 75% "chargeability" factor mixes concepts. Paying/total is about 65%, AED 0 trips are a separate 7.7%, and paired gates (Al Safa N/S, Al Mamzar N/S, once per hour per direction) cause much of the gap. | 9M 2026 mix [D] | S2 | Model the trip mix (peak, off-peak, zero) from reported data. Drop the flat factor. | Fixed: mix taken from reported peak, offpeak and zero trips. |
| A5 | Per-gate "capacity" (2,400 or 3,600 vph) has no lane count, covers one direction only, and is applied to the wrong road at some gates. | Gate config [V] | S2 | Remove. The signal no longer needs capacity. | Fixed: capacity removed. |
| A6 | Summing gates double-counts paired gates. | Paired rule (your notes) | S2 | Handled by modelling at network level from reported trips. | Fixed: modelled at network level from reported trips. |
| A7 | The Ramadan stub returns a flat AED 4. In reality, Ramadan has AED 6 from 09:00-17:00 and a free window of 02:00-07:00. | `get_tariff` [V] | S2 | Build a versioned tariff calendar (section 5). | Fixed: versioned tariff engine with Ramadan tables. |
| A8 | No public holiday or event override. On a Sunday holiday, the normal Mon-Sat schedule applies (e.g. Eid Al Adha 2025). | Press [V] | S3 | Add `holidays.csv` override. | Partly fixed: override works; `holidays.csv` holds National Day only, a human must complete it. |
| A9 | The dashboard planned to compare a toll-only estimate with total reported revenue. That is not like-for-like. | `SALIK_REPORTED` comment [V] | S2 | Compare toll to toll and trips to trips. | Fixed: toll compared with toll, trips with trips. |
| A10 | The full-year extrapolation ignores seasonality. Q3 is the summer trough and Q4 is the peak (Q4 2025 chargeable was +10.8% QoQ [D]). | `annual_revenue_table` [V] | S2 | Extrapolate by quarter using prior-year seasonality. | Fixed: each quarter uses its own T-4 base. |

### B. Data collection

| ID | Issue | Evidence | Sev | Fix | Status |
|---|---|---|---|---|---|
| B1 | GitHub's scheduled triggers are best effort, so runs get throttled and delayed. | Aug: 570 runs, Nov: 90 runs; Dec: 1.4 polls/day [V] | S1 | Use a long-running loop job (one job polls for about 5h45m), queued with a concurrency group. | Fixed in code (loop job plus concurrency). First scheduled run on the default branch to be confirmed. |
| B2 | Delayed runs land in the free window and exit, wasting the run. | 27 of the last 100 runs [V] | S2 | Solved by B1. Also align the free-window guard with the tariff calendar (Ramadan = 02:00-07:00). | Fixed: guard follows the tariff calendar. |
| B3 | Sampling bias: the hour 00:00 has the most polls (155) and 06:00 the fewest (16). Saturdays and Sundays are over-represented. | [V] | S2 | Fixed 15-minute slots. Aggregate by hour x day-type cell with coverage thresholds. | Fixed: 15-minute slots, coverage gate. |
| B4 | Gate coordinates appear mis-snapped. Al Barsha free flow is 35 km/h; Al Safa 68; Al Mamzar 55-61. All should be highway speeds. | Per-gate free-flow stats [V data, I cause] | S1 | Write a probe tool that logs `frc`, segment geometry and bearing. A human verifies each gate on a map. | Fixed: all 20 points Street View confirmed and passing probe run 2 at both zooms (`verified: true`). G03-d1 polls the mainline lane about 200 m from its gantry because the gantry position snaps to the exit ramp. |
| B5 | Al Safa South and Business Bay Crossing (live since 24 Nov 2024) are missing. "Al Safa" is ambiguous. | Gate list [V] | S2 | 10 gates in a config file. | Fixed: 10 gates configured. |
| B6 | Only one direction per gate. The API snaps to a single carriageway. | 1 point per gate [V] | S2 | Two points per gate (one per carriageway), validated by segment bearing. | Fixed: d1 and d2 per gate, validated by bearing in the probe. |
| B7 | Useful fields are discarded: `currentTravelTime`, `freeFlowTravelTime`, `roadClosure`, `frc`, segment coordinates. | `fetch_flow` [V] | S2 | Store all of them in the raw layer. | Fixed: all fields stored. |
| B8 | The poll interval is too coarse for measuring congestion duration. | 30 min [V] | S3 | 15 min. That is 20 points x 76 slots = 1,520 calls/day, within the 2,500 quota. | Fixed: 15 minutes, shared segments polled once. |

### C. Data engineering and infrastructure

| ID | Issue | Evidence | Sev | Fix | Status |
|---|---|---|---|---|---|
| C1 | Raw data and derived numbers are mixed in one CSV, and there is no schema version. | `CSV_COLUMNS` [V] | S2 | Raw layer (API fields only) -> features layer -> model layer. | Fixed: raw layer has API fields only. |
| C2 | One growing CSV plus `docs/index.html` is committed on every run, so git history bloats. | Repo is 2.45 MB after 8 months [V] | S3 | Daily partition files. Deploy Pages via an artifact, not commits. | Partly fixed: raw data is daily partitions; Pages deploys from an artifact once the human switches Pages to "GitHub Actions". `docs/index.html` is kept until then. |
| C3 | The branch name is hard-coded in the workflow, and the default branch is a `claude/...` branch. | `collect.yml` [V] | S3 | Use `${{ github.ref_name }}`. Optionally rename the default branch to `main` (human step). | Partly fixed: `github.ref_name` used; the default branch is still a `claude/...` branch (human step to rename). |
| C4 | If all push retries fail, the job can still pass: the loop's last command is `git pull`, and the job does not exit non-zero. | `collect.yml` [V] | S3 | Fail loudly. Add a data-health check. | Fixed: final push failure exits non-zero. |
| C5 | No concurrency control. Overlapping runs can collide. | [V] | S3 | Add a `concurrency:` group. | Fixed: concurrency group. |
| C6 | The API key is read at import, which breaks tests. Locally, error messages print the full URL including the key (GitHub masks it in Actions logs). | `os.environ[...]`, `print(exc)` [V] | S3 | Read lazily. Redact `key=` from logged errors. | Fixed: lazy key, redacted errors. |
| C7 | No tests, no pinned dependencies, and broad `except Exception`. | [V] | S3 | Add pytest, pin requirements, and record `http_status` and `error` per row. | Fixed: pytest, pinned requirements, status and error per row. |

### D. Dashboard (the site)

| ID | Issue | Evidence | Sev | Fix | Status |
|---|---|---|---|---|---|
| D1 | Headline revenue numbers (AED/hr, AED/day, annual run rate) are presented as estimates but are artefacts of A1-A3 and B1-B3. | `docs/index.html` [V] | S1 | Replace with a nowcast panel showing bear, base and bull ranges. | Fixed in code: ranges only. Live after the Pages switch. |
| D2 | False claims: "Auto-refreshes every 30 min" (no refresh tag; polling is 1-2 times a day) and "All 8 toll gates" (there are 10). | [V] | S3 | Show honest metadata: last successful poll, coverage %. | Fixed in code: honest metadata, no refresh claim. |
| D3 | False precision: veh/hr is shown to the unit. | [V] | S3 | Show congestion state and travel-time index instead. | Fixed in code: congestion state and TTI. |
| D4 | No data-health view, so the collapse in B1 went unnoticed for 3 months. | [V] | S2 | Add a coverage heatmap (hour x date) and an error-rate panel. | Fixed in code: coverage heatmap and error count. |
| D5 | No calibration view. | [V] | S2 | Add a table of reported vs model by quarter, and a backtest error. | Fixed in code: reported vs model table and backtest. |

---

## 5. Target design

**Principle.** Reported trips are the anchor. Traffic data adjusts the anchor's direction. Calendar logic converts trips into AED.

```
ref/            gates.yaml (10 gates x 2 directions, pair ids, verified flags)
                tariffs.py (versioned schedule engine) + holidays.csv + ramadan.csv
                reported.csv (quarterly Salik disclosures with source and derived flags)
collector/      poll loop: 15-min slots, raw API fields only -> data/raw/YYYY/MM/YYYY-MM-DD.csv
analysis/       features.py: per gate-direction-day congestion features with coverage gating
                index.py: network Demand Pressure Index (DPI)
model/          nowcast.py: anchor-and-adjust -> trips (peak, off-peak, zero) -> toll -> total revenue
                backtest.py: rolling-origin test on reported quarters
site/           build.py -> Pages artifact (nowcast, calibration, DPI, data health, methodology)
tools/          probe_gates.py (coordinate and direction verification)
```

**The traffic signal: Demand Pressure Index (DPI) [I].** In congested conditions, a road's throughput sits near capacity. Extra demand then appears as **longer congestion** (peak spreading), not as more cars per hour. So the measurable demand signal is:
- congested minutes (r < 0.7) inside the tariff peak windows, per gate-direction, weighted across gates;
- the mean travel-time index (current/free-flow travel time) in the peak windows.

Track it weekly. Compare it across quarters and, from Q2 2027, year on year. The free-flow regime carries no signal and should be ignored rather than modelled.

**Early evidence, weak but encouraging [V data, I meaning].** Even on the biased sample, the share of congested peak readings rose from 6-13% (Apr-Aug) to 30-37% (Sep-Oct). That matches Salik saying September was its busiest month since February. However, n is tiny (23-25 polls a month) and the return of the school term confounds it. Treat it as a hypothesis to test.

**Nowcast logic.**
1. **Anchor.** Take the YoY growth of the last reported quarter, for chargeable trips and toll revenue.
2. **Scenarios.**
   - Bear: the last YoY gap persists.
   - Base: the gap moves part of the way toward the recent momentum.
   - Bull: the gap closes. Parameters live in config, not code.
3. **Tilt.** Compare quarter-to-date DPI with the same period of the last reported quarter. Until there are 4 or more quarters of overlap, the tilt is **qualitative only** (it says which scenario the data supports and does not change any numbers). After that, estimate an elasticity by regression and report its error.
4. **Mix.** Split chargeable trips into peak, off-peak and zero using the last reported quarter's mix (or the same quarter of the prior year, for Ramadan or seasonal quarters).
5. **AED.** Toll = 6P + 4O. Total = toll + non-toll (last quarter's non-toll, adjustable).
6. **Full year.** Reported YTD + nowcast of the remaining quarter(s).

**What TomTom can and cannot do here.**
- **Can:** congestion level and duration, travel time, closures, and the timing of recovery or disruption.
- **Cannot:** vehicle counts, revenue, or the paired-gate and exemption mix.
- **Gap to close:** a historical baseline. Without 2025 data on the same segments, YoY comparison is impossible until April 2027. Two things to investigate: TomTom Traffic Stats (historical speeds on chosen segments) and the public TomTom Traffic Index city series for Dubai.

---

## 6. Ballpark FY2026 (my arithmetic, not a forecast) [D/I]

Q3 2026 toll revenue was -7.5% YoY (607.3 vs 656.7). Apply three scenarios to Q4 2025 toll revenue of 723.3:

| Scenario | Q4 YoY | Q4 toll | FY26 toll | FY26 total* | vs FY25 3,096.9 |
|---|---|---|---|---|---|
| Bear (gap persists) | -7.5% | 669 | 2,479 | ~2,884 | -6.9% |
| Base (gap halves) | -3.8% | 696 | 2,506 | ~2,911 | -6.0% |
| Bull (full recovery) | 0% | 723 | 2,533 | ~2,938 | -5.1% |

\*Total = 9M reported 2,117 + Q4 toll + Q4 non-toll of about 98 (held at the Q3 level).

Cross-check: running the same scenarios through trips instead (chargeable trips x Q3 2026 mix x tariff) gives a Q4 toll of 674 / 701 / 728. That is within 1% of the toll path, so the method is internally consistent [D].

Caveats:
- The retrospective VAT adjustment (July 2022 to March 2026) and any year-end fines true-up could move reported figures.
- The Q4 2025 base is derived, not reported.

---

## 7. Validation: what "good" looks like

- **Tariff engine:** 100% pass on boundary tests (section 4 of PROMPT.md).
- **Revenue identity:** reproduces reported toll revenue within 0.5% for every period with a peak/off-peak split.
- **Data health:** at least 90% of expected slots filled per week, and an alert if below 70%.
- **Backtest:** rolling-origin error on reported quarters, published on the dashboard. Example [D]: a naive "gap persists" forecast made after Q2 2026 would have predicted Q3 chargeable trips of 126.0m against an actual 140.8m (-10.5% error). That is why ranges matter.
- **Signal validity, from Q2 2027:** the correlation of quarterly DPI change with reported trip change. If it is not positive and stable, demote the signal to a monitoring tool and say so.

---

## 8. Roadmap

| Priority | Work | Owner |
|---|---|---|
| 1 | Stop the bleeding: loop collector, 10 gates x 2 directions, raw fields, 15-min slots | Sonnet (Phase 1-2) |
| 2 | Verify every gate point on a map using the probe output | **You** |
| 3 | Tariff calendar + reported.csv + revenue identity tests | Sonnet (Phase 1) |
| 4 | Features, DPI and coverage-gated aggregation | Sonnet (Phase 3) |
| 5 | Nowcast + backtest | Sonnet (Phase 4) |
| 6 | Dashboard rebuild | Sonnet (Phase 5) |
| 7 | Confirm reported.csv against Salik IR PDFs; add Ramadan 2027 and 2027 holidays when announced | **You** |
| 8 | Investigate a historical baseline (TomTom Traffic Stats, TomTom Traffic Index) and macro cross-checks (DXB passengers, Dubai hotel occupancy, Dubai population) | **You** |

---

## 9. Sources

- FY2025 results: [Dubai Media Office](https://mediaoffice.ae/en/news/2026/march/04-03/salik), [Emirates 24|7](https://www.emirates247.com/uae/salik-reports-fy-2025-revenue-of-aed-3-10-billion-up-35-1-yoy-2026-03-04-1.744565), [Khaleej Times](https://www.khaleejtimes.com/business/higher-toll-usage-fine-revenues-boost-saliks-2025-profit-to-dh155-billion)
- Q1 2026: [WAM](https://www.wam.ae/en/article/c05qhcg-salik-reports-revenue-aed-7289-million), [The National](https://thenationalnews.com/news/uae/2026/05/11/dubais-salik-reports-decline-of-13-million-journeys-and-revenue-drop-amid-iran-war/)
- H1 2026: [Khaleej Times](https://www.khaleejtimes.com/business/saliks-h1-profits-drop-87-as-fines-number-of-trips-decline), [The National](https://www.thenationalnews.com/news/uae/2026/08/05/dubais-salik-reports-gradual-rebound-after-40-million-fewer-journeys-in-first-half-of-year/)
- 9M 2026: [WAM](https://www.wam.ae/en/article/c38h3or-salik-records-net-profit-aed1-billion-during-first), [Gulf News](https://gulfnews.com/business/salik-nine-month-profit-tops-dh1-billion-q3-trips-rebound-4-1.500746121), [Khaleej Times](https://www.khaleejtimes.com/salik-profit-falls-86-to-dh105-billion-despite-65-rise-in-fines-revenue-to-dh220-million)
- Tariff rules and the Sunday holiday exception: [DFM disclosure](https://feeds.dfm.ae/documents/2025/Jan/17/9906c2f1-e48d-4ab1-afd3-1b59b4f7b252/General%20Disclosure%20F.pdf), [The National, Eid 2025](https://www.thenationalnews.com/news/uae/2025/06/04/dubais-salik-announces-road-toll-rates-for-eid-al-adha)
- TomTom Flow Segment Data: [docs](https://docs.tomtom.com/traffic-api/documentation/traffic-flow/flow-segment-data)
- Press figures should be confirmed against Salik's own IR releases before use in a published model.
