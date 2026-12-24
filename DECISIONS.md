# Decisions log

Decisions made by the user during the build. Later phases must follow these over the original PROMPT.md where they differ.

## After Phase 0 (2026-12-08)
1. **Raw schema gets an `attempts` column.** One row per (slot, point) holding the final outcome. The daily quota counts API calls (sum of `attempts`), not rows.
2. **Zoom 10 per point** in `ref/gates.yaml` (`zoom` field on each point). Revisit after the probe.
3. **probe.yml triggers on `workflow_dispatch` and on push to the working branch when `ref/gates.yaml` changes**, so the probe can run without merging. Nothing is merged to the default branch.
4. **reported.csv:** 9M-2026 `zero_trips` 44.5 is kept as reported (rounding). Q3-2026 `total_rev` 705.3 is sourced from WAM and Gulf News 9M-2026 coverage.
5. **Recovery-mode `bear_closure` is -0.5** (the YoY gap widens by half), so bear can show deterioration. `g_s = g_last x (1 - closure)`. Phase 4 `ref/model.yaml` must use `recovery: {bear_closure: -0.5, base_closure: 0.5, bull_closure: 1.0}`.
6. **Identity tolerance** for the chargeable split is 0.1 + 1e-6 (float noise). **Tilt label** is "QoQ, not seasonally adjusted".

## Phase 4 reference numbers with bear_closure = -0.5
Worked example (T = Q4-2026, L = Q3-2026, mix = Q3-2026):

| | chargeable | peak | offpeak | toll (trips path) | toll (toll path) | FY-2026 total |
|---|---|---|---|---|---|---|
| bear | 149.66 | 55.70 | 78.02 | 646.2 | 641.7 | 2861.2 |
| base | 162.29 | 60.40 | 84.60 | 700.8 | 696.1 | 2915.8 |
| bull | 168.60 | 62.75 | 87.89 | 728.0 | 723.3 | 2943.0 |

Base vs FY-2025 3096.9: -5.85%. Bear: -7.6%. Bull: -5.0%. Trips vs toll path gap 0.66% to 0.71%.

Backtest (recovery mode):

| Quarter | bear | base | bull | actual | in range |
|---|---|---|---|---|---|
| Q2-2026 | 141.8 | 154.2 | 160.4 | 132.8 | no |
| Q3-2026 | 112.9 | 139.1 | 152.2 | 140.8 | yes |

## Phases 3 and 4 build notes (2026-12-15)
- Phase 3 (features, DPI) and Phase 4 (nowcast, backtest) were built together. `ref/model.yaml` holds all parameters; bear_closure is -0.5 per decision 5.
- The Q4-2026 worked example and the Q2/Q3-2026 backtest reproduce the numbers above to 0.1.
- Legacy data cannot produce a headline DPI: best peak-window coverage is 41% against the 60% gate, so every legacy window is NaN. Do not report a legacy DPI trend.
- `ref/history_pre2025.csv` (from the free-data workbook, Q1-2022 to Q3-2024, measure = revenue-generating trips, flat AED 4) supports a supplementary trend-mode backtest only. It must never be chained to the 2025+ chargeable-trips series.
- Points that share a TomTom segment (poll_group) keep their own weights in the DPI.
7. **Trend band widened to +/-6pp** (was 3pp; 2026-12-15). On the pre-2025 history the 3pp band held 2 of 6 quarters, 6pp holds 5 of 6.

## 2026-12-24: one question, leaner schedule
8. **Headline is a quarter call** (Rising, Flat, Falling, Not enough data) from like-for-like evening readings; see README. The traffic tilt and Demand Pressure Index left the dashboard.
9. **Monthly cap replaces the daily one**: 20,000 free calls a month, no new run from 19,000. The probe workflow is manual only, so a config edit cannot spend calls outside the count.
10. **The old 8 points are back as a separate series** and never mixed with the 20 gate points.
11. **reported.csv uses Salik's releases** for every row. The Q4-2026 worked example moved slightly: base toll (trips path) 700.8 to 699.6, FY-2026 base 2,915.8 to 2,914.9.
12. **Airport Tunnel weight is 6.2** (Q3-2026 paid trips on Salik's slide), not the 5.9 in the request, which is the Q2-2026 taxi figure.

