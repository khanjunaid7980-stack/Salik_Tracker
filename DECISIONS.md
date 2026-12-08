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
