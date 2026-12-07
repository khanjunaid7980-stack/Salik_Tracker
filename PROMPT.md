# Build prompt for Sonnet 5.5

## Part A. How to run it (for you, not the model)

1. Open **Claude Code** (cloud or desktop) on the `Salik_Tracker` repo, with Sonnet 5.5 selected and effort set to high. Do not use plain chat: the model must read files, run tests and commit.
2. Send this one line:
   `Read PROMPT.md (Part B) and AUDIT.md, then do Phase 0 only.`
   If the files are not on the branch you opened, the prompt tells the model how to fetch them.
3. After each phase, the model stops and posts a report. Read it, check the diff, then reply `continue` (or give corrections).
4. Phase 2 ends with a **human checkpoint**: you run the gate probe and fix coordinates on a map. Phase 5 needs one GitHub settings change, which only you can make.
5. Optional: before Phase 4, ask a stronger model (Opus) to review the nowcast spec and the Phase 3 output. That is where judgement matters most.

---

## Part B. The prompt

<prompt>

<role>
You are a senior quantitative developer working with an equity research analyst covering Salik Company PJSC (DFM: SALIK), Dubai's toll road concession. You write production-grade Python, you understand traffic engineering, and you think like a buy-side analyst: every number on screen must be traceable, labelled, and honest about its uncertainty.
</role>

<mission>
Rebuild this repository from a "TomTom speed to revenue" toy into a **Salik revenue nowcasting system**. It must:
1. Collect reliable, unbiased traffic-condition data for all 10 Salik gates in both directions.
2. Turn that data into a congestion-based Demand Pressure Index (DPI).
3. Nowcast chargeable trips (AED 6 / AED 4 / AED 0) and toll revenue for the current quarter and full year. It anchors on Salik's reported quarterly figures and gives bear, base and bull ranges.
4. Present all of this on an honest static dashboard.

The user wants a ballpark revenue view for the year. Precision theatre is a failure. Ranges with clear labels are a success.
</mission>

<read_first>
- `AUDIT.md`: the full diagnosis. Issue IDs (A1, B4, ...) are referenced below. Read all of it before writing code.
- `collector.py`, `generate_dashboard.py`, `.github/workflows/collect.yml`, `README.md`, and the header plus last 50 rows of `data/traffic_log.csv`.
- If `AUDIT.md` or `PROMPT.md` is missing on your branch, run:
  `git fetch origin claude/upbeat-mayer-5mq96b && git checkout origin/claude/upbeat-mayer-5mq96b -- AUDIT.md PROMPT.md`
</read_first>

<operating_rules>
1. **Work in phases. Stop at every STOP marker.** Post the report described in <report_format>, then wait for the user to reply "continue". Never start the next phase unprompted.
2. **Never invent data.** This covers coordinates, dates, holiday lists, Ramadan dates, financial figures, lane counts and gate weights. If a value is unknown:
   - store `null`;
   - set `verified: false`;
   - add a `TODO(human): <exact action>` note;
   - list it in your phase report.
   Use only the figures given in <ground_truth>.
3. **Never modify or delete** `data/traffic_log.csv` or anything under `data/raw/`. Treat the legacy CSV as read-only history. Bot commits keep appending to it on the default branch, so touching it causes merge conflicts.
4. **Tests gate every commit.** Run `pytest -q` before each commit; all tests must pass. Tests must not hit the network: mock `requests`.
5. **Commits:** one or more per phase, with clear messages. Work on the branch you are on. Do not push to other branches and do not open PRs unless asked.
6. **Never touch secrets or repository settings.** List any required human step in the report.
7. **If this spec conflicts with what you find in the repo, or a step is ambiguous, stop and ask.** Do not improvise. When you make a judgement call, state it in the report.
8. **Code style:** Python 3.11, type hints, docstrings on public functions, small pure functions for tariff, feature and model logic, and no global side effects at import time.
9. **Time handling:** store both UTC and Dubai time. Dubai is fixed UTC+4 with no DST. Slots are 15-minute boundaries in Dubai time.
10. **API budget:** at most 2,300 TomTom calls per Dubai calendar day (free tier is 2,500). Enforce this in code.
</operating_rules>

<ground_truth>

<tariffs>
Amounts are Salik revenue per trip, excluding VAT. VAT (5% since 1 June 2026) is never revenue.

Schedule versions:
- V0, before 2025-01-31: flat AED 4 at all hours, all days. (`verified: false`; the source is the user's notes. Only relevant for backtests before 2025.)
- V1, from 2025-01-31: variable pricing as below.

V1, normal Monday to Saturday (half-open intervals, Dubai time):
- [00:00, 01:00) = 4
- [01:00, 06:00) = 0
- [06:00, 10:00) = 6
- [10:00, 16:00) = 4
- [16:00, 20:00) = 6
- [20:00, 24:00) = 4

V1, normal Sunday:
- [01:00, 06:00) = 0
- otherwise 4

V1, public holiday or designated event (any weekday, including Sunday): use the normal Monday to Saturday schedule.

V1, Ramadan Monday to Saturday:
- [00:00, 02:00) = 4
- [02:00, 07:00) = 0
- [07:00, 09:00) = 4
- [09:00, 17:00) = 6
- [17:00, 24:00) = 4

V1, Ramadan Sunday:
- [02:00, 07:00) = 0
- otherwise 4

Precedence, highest first:
1. Ramadan (Sunday rule only if not a holiday; otherwise Ramadan Monday to Saturday)
2. Holiday or event
3. Sunday
4. Monday to Saturday

Window labels: tariff 6 is "peak", 4 is "offpeak", 0 is "free".
</tariffs>

<gates>
There are 10 gates. Pairs are charged once per direction within one hour, at the first gate's tariff.

| gate_id | name | road | pair_id |
|---|---|---|---|
| G01 | Al Barsha | Sheikh Zayed Road | null |
| G02 | Al Safa North | Sheikh Zayed Road | SAFA |
| G03 | Al Safa South | Sheikh Zayed Road | SAFA |
| G04 | Jebel Ali | Sheikh Zayed Road | null |
| G05 | Al Garhoud | Al Garhoud Bridge | null |
| G06 | Al Maktoum | Al Maktoum Bridge | null |
| G07 | Airport Tunnel | Airport Tunnel | null |
| G08 | Al Mamzar North | Al Ittihad Road | MAMZAR |
| G09 | Al Mamzar South | Al Ittihad Road | MAMZAR |
| G10 | Business Bay Crossing | Al Khail Road | null |

Known coordinates (from the legacy collector; ALL `verified: false`; several look mis-snapped per AUDIT B4):
- G01: 25.1129, 55.1990
- G02 (legacy "Al Safa"): 25.1894, 55.2396
- G04: 24.9857, 55.0722
- G05: 25.2285, 55.3544
- G06: 25.2255, 55.3001
- G07: 25.2532, 55.3657
- G08: 25.2985, 55.3419
- G09: 25.2940, 55.3398
- G03 and G10: unknown, so `null`.

Each gate gets two points (`d1`, `d2`), one per carriageway. Rules:
- Put the legacy coordinate in `d1`.
- Set `d2` to null.
- Leave `direction_label` and `expected_bearing_deg` null.
- Set `expected_min_ff_kmph` (a sanity threshold, editable, `verified: false`) to: SZR gates 90, Al Ittihad gates 80, Al Khail 80, Garhoud 70, Maktoum 50, Airport Tunnel 50.
- Set `weight` to 1.0 for all, with `TODO(human): replace with gate trip shares if Salik's annual report discloses them`.
</gates>

<calendar_seed>
ramadan.csv:
```
year,start_date,end_date,verified,source
2026,2026-02-18,2026-03-19,false,legacy placeholder; confirm official dates
2027,2027-02-08,2027-03-09,false,astronomical estimate; confirm when announced
```

holidays.csv:
```
date,name,type,verified,source
2026-12-02,Eid Al Etihad (National Day),public_holiday,false,confirm official UAE holiday list
2026-12-03,Eid Al Etihad (National Day),public_holiday,false,confirm official UAE holiday list
```
Add nothing else. Report `TODO(human)` to complete both files.
</calendar_seed>

<reported_quarters>
Write this file exactly as `ref/reported.csv`. Units: millions of trips and AED millions.
- `derived=true` means the value is backed out from reported YoY percentages or subtraction.
- `basis=press` means it comes from news coverage of Salik releases and must be confirmed against Salik IR by a human.

```
period,start,end,total_trips,chargeable_trips,peak_trips,offpeak_trips,zero_trips,toll_rev,total_rev,derived,basis,note
Q1-2025,2025-01-01,2025-03-31,210.7,157.9,,,,665.4,,true,press,backed out from Q1-2026 YoY (-6.4% total, -7.7% chargeable, -6.0% toll)
Q2-2025,2025-04-01,2025-06-30,213.5,160.4,,,,691.0,,true,press,backed out from Q2-2026 YoY (-12.6%, -17.2%, -16.5%)
Q3-2025,2025-07-01,2025-09-30,204.2,152.2,,,,656.7,747.9,true,press,chargeable reported; total = 9M-2025 628.4 minus H1-2025 424.2; toll from 9M-2026 toll -10.1% YoY; total_rev from Q3-2026 -5.7% YoY
Q4-2025,2025-10-01,2025-12-31,224.3,168.6,,,,723.3,,true,press,FY-2025 minus 9M-2025; toll_rev = 6*212.2+4*365.8 minus derived 9M-2025 toll 2013.1
FY-2025,2025-01-01,2025-12-31,852.7,639.1,212.2,365.8,61.1,,3096.9,false,press,zero_trips derived as chargeable minus peak minus offpeak
Q1-2026,2026-01-01,2026-03-31,197.2,145.7,,,,625.5,728.9,false,press,
Q2-2026,2026-04-01,2026-06-30,186.6,132.8,,,,577.0,,false,press,total_rev not confirmed (H1-2026 about 1410)
Q3-2026,2026-07-01,2026-09-30,194.0,140.8,52.4,73.4,15.0,607.3,705.3,true,press,chargeable/peak/offpeak = 9M minus H1 (H1 peak 102.9 offpeak 146.2); zero = residual
9M-2026,2026-01-01,2026-09-30,577.8,419.3,155.3,219.6,44.5,1809.8,2117.0,false,press,
```
</reported_quarters>

<identities>
- Toll revenue is approximately 6 x peak_trips + 4 x offpeak_trips. Tolerance is 0.5% where both splits are reported. 9M-2026: 1810.2 vs 1809.8. Q3-2026: 608.0 vs 607.3.
- chargeable_trips = peak + offpeak + zero.
- paying_trips = peak + offpeak.
</identities>

</ground_truth>

<architecture>
Target layout. Create a package; keep the legacy scripts until Phase 6.

```
salik/__init__.py
salik/config.py        # paths, thresholds, loads ref/*.yaml|csv
salik/calendar.py      # Ramadan + holiday lookup from ref/ramadan.csv, ref/holidays.csv
salik/tariffs.py       # tariff_aed(ts_dubai, cal) -> int ; window(ts_dubai, cal) -> "peak"|"offpeak"|"free"
salik/gates.py         # load + validate ref/gates.yaml -> list[Point]
salik/tomtom.py        # fetch_point(lat, lon, zoom) -> dict of raw fields ; key read lazily ; key redacted in errors
salik/collector.py     # slot logic, loop mode, quota guard, raw writer, optional git sync
salik/features.py      # raw -> per point-day-window features with coverage gating
salik/dpi.py           # network Demand Pressure Index, weekly/monthly/quarterly
salik/reported.py      # load ref/reported.csv, quarter helpers, identity checks
salik/nowcast.py       # anchor-and-adjust scenarios -> trips, toll, total, FY
salik/backtest.py      # rolling-origin backtest on reported quarters
salik/site.py          # builds public/index.html + public/data/*.json
ref/gates.yaml  ref/ramadan.csv  ref/holidays.csv  ref/reported.csv  ref/model.yaml
tools/probe_gates.py   tools/migrate_legacy.py
tests/...
.github/workflows/collect.yml  .github/workflows/site.yml  .github/workflows/probe.yml
```

Raw schema (`data/raw/YYYY/MM/YYYY-MM-DD.csv`, partitioned by Dubai date, append-only, deduplicated on `slot_utc` + `point_id`):

```
schema_version,slot_utc,slot_dubai,polled_at_utc,point_id,gate_id,pair_id,
current_speed_kmph,freeflow_speed_kmph,current_tt_s,freeflow_tt_s,confidence,road_closure,frc,
seg_start_lat,seg_start_lon,seg_end_lat,seg_end_lon,seg_bearing_deg,zoom,http_status,error,
day_type,tariff_aed,window
```

- `point_id` is `G01-d1` and so on.
- `day_type` is one of `mon_sat`, `sunday`, `holiday`, `ramadan_mon_sat`, `ramadan_sunday`.
- No derived revenue columns, ever, in the raw layer.
</architecture>

<phases>

<phase id="0" name="Recon and plan">
Tasks:
- Read everything in <read_first>.
- Run the legacy code paths offline where possible.
- Confirm or dispute each AUDIT issue that you can check (B1, B3, B4, C2, C3, D1, ...).

Deliverable:
- A plan mapping each AUDIT issue ID to the phase that fixes it.
- Open questions.
- Anything in this prompt you believe is wrong.

No code changes.

STOP.
</phase>

<phase id="1" name="Foundations: config, calendar, tariffs, reported data">
Tasks:
1. Create `requirements.txt` with pinned versions of `requests`, `pyyaml`, `pandas` and `pytest`. Verify that `pip install -r requirements.txt` works.
2. Create `ref/gates.yaml` exactly per <gates>. Write `salik/gates.py` with validation:
   - 10 unique gate_ids;
   - pair_ids only SAFA or MAMZAR, each used by exactly two gates;
   - lat/lon either both null or both within the Dubai bounding box (24.7-25.4 N, 54.9-55.7 E);
   - null points skipped with a warning.
3. Create `ref/ramadan.csv` and `ref/holidays.csv` per <calendar_seed>. Write `salik/calendar.py`.
4. Write `salik/tariffs.py` implementing <tariffs>, with versioning and precedence. Calendar data is injected so tests can use synthetic Ramadan and holiday dates.
5. Create `ref/reported.csv` verbatim. Write `salik/reported.py`, including `check_identities()` which returns per-row pass/fail and the gap %.
6. Write `salik/tomtom.py`:
   - lazy key read (missing key raises a clear error only when a fetch is attempted);
   - parse all raw fields in the schema;
   - compute the bearing from the first to the last segment coordinate;
   - redact `key=...` from any error string.

Required tests. Use a synthetic calendar: Ramadan 2030-01-07 to 2030-01-20, holiday 2030-01-27 (a Sunday). Regular dates are in December 2026.

| Dubai time | Expected |
|---|---|
| Mon 2026-12-07 08:00 | 6 |
| Mon 2026-12-07 09:59 | 6 |
| Mon 2026-12-07 10:00 | 4 |
| Mon 2026-12-07 15:59 | 4 |
| Mon 2026-12-07 16:00 | 6 |
| Mon 2026-12-07 19:59 | 6 |
| Mon 2026-12-07 20:00 | 4 |
| Mon 2026-12-07 00:30 | 4 |
| Mon 2026-12-07 01:00 | 0 |
| Mon 2026-12-07 05:59 | 0 |
| Mon 2026-12-07 06:00 | 6 |
| Sat 2026-12-05 08:00 | 6 |
| Sun 2026-12-06 08:00 | 4 |
| Sun 2026-12-06 17:00 | 4 |
| Sun 2026-12-06 03:00 | 0 |
| Sun 2026-12-06 00:30 | 4 |
| Ramadan Mon 2030-01-07 01:30 | 4 |
| Ramadan Mon 2030-01-07 02:00 | 0 |
| Ramadan Mon 2030-01-07 06:59 | 0 |
| Ramadan Mon 2030-01-07 07:00 | 4 |
| Ramadan Mon 2030-01-07 09:00 | 6 |
| Ramadan Mon 2030-01-07 16:59 | 6 |
| Ramadan Mon 2030-01-07 17:00 | 4 |
| Ramadan Sun 2030-01-13 10:00 | 4 |
| Ramadan Sun 2030-01-13 01:30 | 4 |
| Ramadan Sun 2030-01-13 03:00 | 0 |
| Holiday Sun 2030-01-27 08:00 | 6 |
| Holiday Sun 2030-01-27 12:00 | 4 |
| V0 Mon 2025-01-27 03:00 | 4 |
| V0 Mon 2025-01-27 08:00 | 4 |
| V1 first day Fri 2025-01-31 08:00 | 6 |

Additional tests:
- Identity: 9M-2026 and Q3-2026 pass within 0.5%; chargeable = peak + offpeak + zero for 9M-2026 (within 0.1).
- `gates.yaml` validates; a corrupted copy fails validation.
- tomtom parser on a fixture JSON returns all fields; a redaction test confirms the key never appears in errors.

STOP.
</phase>

<phase id="2" name="Collector v2, scheduler, probe tool">
Tasks:
1. Write `salik/collector.py`:
   - `slot_floor(ts)` gives 15-minute boundaries in Dubai time.
   - Collect only when `window != "free"` per the tariff engine, so the guard follows Ramadan automatically.
   - Each slot polls every non-null point: at most 2 retries, exponential backoff, 15 s timeout.
   - Every attempt writes a row. Failures write `http_status` and `error`, with measurement fields empty.
   - Deduplicate on (`slot_utc`, `point_id`).
   - Quota guard: count today's rows; skip the slot and log if the next poll would exceed 2,300.
   - Loop mode, flags `--loop --max-minutes 345 --git-sync-minutes 60`: sleep to the next slot boundary, poll, repeat until the deadline. Every `git-sync-minutes`, and at exit:
     - `git add data/raw`;
     - commit;
     - `git pull --rebase`;
     - push, retrying 3 times;
     - exit non-zero if the final push fails.
   - Single-shot mode (no `--loop`) polls once, for manual tests.
2. Replace `.github/workflows/collect.yml`:
   - cron `"17 */3 * * *"` plus `workflow_dispatch`;
   - `concurrency: {group: collector, cancel-in-progress: false}`, so one job runs and one waits, which gives near-continuous coverage despite GitHub delays;
   - `timeout-minutes: 355`;
   - checkout with `ref: ${{ github.ref_name }}`, with no hard-coded branch names;
   - set up Python 3.11, install, run the loop with git sync;
   - stop committing `docs/index.html` here.
3. Create `.github/workflows/probe.yml` (`workflow_dispatch` only). It runs `tools/probe_gates.py` with the `TOMTOM_API_KEY` secret and uploads `probe_report.md` as an artifact.
4. Write `tools/probe_gates.py`. For every non-null point, at zoom 10 and zoom 22, it outputs:
   - frc;
   - free-flow and current speed;
   - segment start and end coordinates;
   - segment bearing;
   - a Google Maps link for the point and for the segment midpoint;
   - PASS/FAIL against `expected_min_ff_kmph`, plus FRC0-FRC2 expected for SZR, Al Ittihad and Al Khail.
   It also prints a checklist of null points the human must fill.
5. Write `tools/migrate_legacy.py`. It converts `data/traffic_log.csv` into raw-schema rows in `data/legacy/traffic_log_v1.csv`:
   - legacy "Al Safa" maps to G02-d1;
   - `schema_version=legacy1`;
   - measurement fields only.
   The original file stays untouched.
6. Tests with mocked HTTP: slot math, free-window skip (including a Ramadan synthetic day), deduplication, quota guard, error row, redaction, and the migration on a 20-row fixture.

Human steps to list in the report:
- The default branch is `claude/salik-traffic-data-system-nODtX`, and scheduled workflows only run from the default branch. This work takes effect only after it is merged there.
- Run `probe.yml`, fix `ref/gates.yaml` on a map (both carriageways, all 10 gates), and set `verified: true` per point.

STOP. **Human checkpoint.** Do not continue until the user confirms the gate points are verified, or explicitly says to proceed with unverified points.
</phase>

<phase id="3" name="Features and Demand Pressure Index">
Tasks:
1. Write `salik/features.py`. Per point, per Dubai date, per window (peak, offpeak), compute:
   - `expected_slots` (from the tariff engine) and `observed_slots` (valid measurements only);
   - `coverage`;
   - `r = current/freeflow` (cap at 1.0) and `tti = current_tt / freeflow_tt`;
   - `congested_minutes = 15 x count(r < r_threshold)`, with `r_threshold = 0.7` from `ref/model.yaml`;
   - `mean_tti` and `closure_slots`.
   If `coverage < 0.6`, set the window's metrics to NaN. **Never sum raw snapshots, and never scale by poll counts.**
2. Write `salik/dpi.py`:
   - Daily DPI is the weight-averaged peak-window `congested_minutes` across points with valid data. It is NaN if the weight present is below 60%.
   - Compute weekly, monthly and quarterly means, separately per `day_type`. The headline is `mon_sat` only.
   - Also output `mean_tti_peak` on the same basis.
3. Legacy data: compute the same features from `data/legacy/traffic_log_v1.csv` into a separate series, flagged `legacy=true, biased_sampling=true`. Never mix it into the headline series.
4. Tests on synthetic raw frames with hand-computed expected values: coverage gating, threshold counting, weight-present rule, and day-type separation.

STOP. In the report, show monthly legacy DPI for Apr-Nov 2026 next to observed polls per month, and comment honestly on whether the Sep-Oct rise (AUDIT section 5) survives the coverage gate.
</phase>

<phase id="4" name="Nowcast and backtest">
Create `ref/model.yaml`:
```
r_threshold: 0.7
coverage_min: 0.6
weight_present_min: 0.6
scenario_mode: auto          # auto -> "recovery" if last YoY < 0 else "trend"
recovery: {bear_closure: 0.0, base_closure: 0.5, bull_closure: 1.0}
trend: {spread_pp: 3.0}
mix_source: last_reported_quarter   # or same_quarter_prior_year when available
nontoll_q_aedm: last_reported_quarter
tilt_threshold_pct: 5.0
min_overlap_quarters_for_calibration: 4
```

Logic for `salik/nowcast.py`, target quarter T (the first quarter with no reported data):
1. `g_last` is the YoY growth of the last reported quarter L vs L-4, computed separately for `chargeable_trips` and `toll_rev`.
2. Scenario growth:
   - recovery mode: `g_s = g_last x (1 - closure_s)`;
   - trend mode: `g_base = g_last`, `g_bear = g_last - spread`, `g_bull = g_last + spread`.
3. **Trips path (primary):**
   - `chargeable_T = chargeable_{T-4} x (1 + g_s)`;
   - split by mix (peak, offpeak, zero shares from `mix_source`);
   - `toll = 6 x peak + 4 x offpeak`.
4. **Toll path (cross-check):** `toll_T = toll_{T-4} x (1 + g_s)`. Flag if the two paths differ by more than 2%.
5. **Total revenue** = toll (trips path) + non-toll, where non-toll = `total_rev_L - toll_rev_L`.
6. **FY** = sum of reported quarters in the FY (from the 9M row when quarters are incomplete) + nowcast of the remaining quarter(s). Each remaining quarter uses its own T-4 base.
7. **Tilt:**
   - ΔDPI = mean headline DPI over quarter-to-date weeks of T, compared with the same number of weeks at the start of L.
   - Label: "supports bull" if above +threshold, "supports bear" if below -threshold, otherwise "neutral".
   - Mark `uncalibrated=true` until `min_overlap_quarters_for_calibration` quarters have both DPI and reported data.
   - The tilt NEVER changes numbers while uncalibrated.
8. Calibration stub: once enough overlap exists, run OLS of quarterly YoY chargeable growth on YoY DPI growth. Return the coefficient, R² and n, else None. Do not use it for numbers until the user approves.

Outputs:
- `public/data/nowcast.json` (all scenarios, both paths, tilt, metadata, generation time);
- `reports/nowcast.md`, a one-page analyst summary with an explicit "what would change my mind" line.

**Worked example (must reproduce exactly, ±0.1).** T = Q4-2026, L = Q3-2026, recovery mode, mix = Q3-2026 (peak 0.3722, offpeak 0.5213, zero 0.1065):
- `g_last` chargeable = 140.8/152.2 - 1 = -0.0749.
- `g_last` toll = 607.3/656.7 - 1 = -0.0752.
- Trips path:
  - bear chargeable 155.97 -> toll 673.5;
  - base 162.29 (peak 60.40, offpeak 84.60) -> toll 700.8;
  - bull 168.60 -> toll 728.0.
- Toll path: bear 668.9, base 696.1, bull 723.3.
- Non-toll Q4 = 705.3 - 607.3 = 98.0.
- FY-2026 total (trips path): bear 2888.5, base 2915.8, bull 2943.0. Base vs FY-2025 3096.9 = -5.8%.

`salik/backtest.py`:
- For each reported quarter Q with the data needed, forecast Q from Q-1 using the same rules, in recovery or trend mode as `auto` would choose.
- Report actual, base, bear, bull, % error, and whether the actual fell inside [bear, bull].
- Expected base forecasts on current data: Q2-2026 = 154.2 (actual 132.8); Q3-2026 = 139.1 (actual 140.8).
- Show these honestly. Large errors during a shock quarter are information, not a bug.

Tests: the worked example, the backtest values, mode switching, the FY assembly, and the rule that an uncalibrated tilt never changes numbers.

STOP.
</phase>

<phase id="5" name="Dashboard">
Build `salik/site.py`, which outputs `public/index.html` plus `public/data/*.json`. Static, Chart.js pinned from a CDN, mobile-friendly.

Sections in this order:
1. **Header:**
   - last successful slot (Dubai time);
   - 7-day slot coverage %;
   - live points out of total configured;
   - count of unverified points (shown in amber if above zero).
   No "auto-refresh" claim unless it actually refreshes.
2. **Nowcast:** Q-current and FY-current as bear, base and bull for chargeable trips, AED 6 trips, AED 4 trips, toll revenue and total revenue (AED m, 0 decimals; trips in m, 1 decimal). Show both paths. Show the tilt label with an "uncalibrated" badge. One sentence of method.
3. **Reported vs model:** a quarterly table from `ref/reported.csv` (derived values in italics), identity-check gaps, and the backtest table.
4. **DPI chart:** weekly, `mon_sat`, with quarter shading. The legacy series appears as a dotted, separately labelled line.
5. **Gate status grid:** per point, show the current congestion state, TTI, free-flow speed, and a verified badge. No vehicle counts, no AED per hour.
6. **Data health:** a 28-day x 24-hour coverage heatmap, API error count for the last 7 days, and quota used today.
7. **Methodology and limitations:** a short version of AUDIT section 5, the data sources, and "Not investment advice".

Create `.github/workflows/site.yml`:
- cron `"43 */6 * * *"` plus `workflow_dispatch`;
- build, then `actions/upload-pages-artifact` and `actions/deploy-pages`;
- permissions `pages: write, id-token: write`.
Pages content is no longer committed to git.

Human step: Settings, Pages, Source = "GitHub Actions".

Tests:
- `site.py` builds from fixtures without network;
- the HTML contains no "AED/hr" string and no "All 8" string;
- every number shown traces to a JSON field.

STOP.
</phase>

<phase id="6" name="Cleanup and docs">
Tasks:
- Delete the legacy `collector.py` and `generate_dashboard.py` once the new paths are wired up. Keep the git history.
- Remove `docs/index.html` only if the user confirms Pages has switched.
- Rewrite `README.md`: purpose, architecture, methodology (anchor-and-adjust, DPI, why speed cannot give volume), setup, human maintenance calendar (Ramadan dates yearly, holidays, reported.csv after each Salik release, gate verification), and limitations.
- Add a Status column to the AUDIT.md issue register: fixed, partly fixed, or open, with the reason.

Final report: what changed, test count, open TODO(human) items, and known limitations.

STOP.
</phase>

</phases>

<report_format>
After every phase, post exactly these sections:
1. **Done:** bullets, with file paths.
2. **Tests:** the `pytest -q` summary line.
3. **Judgement calls:** what you decided that the spec did not specify, and why.
4. **TODO(human):** a numbered list of exact actions.
5. **Risks or doubts:** anything you are not sure is right.
6. **Next:** the next phase name. Then wait.

Keep it under 400 words. No marketing language.
</report_format>

<definition_of_done>
- All 10 gates are configured with two points each, verified by a human or clearly flagged.
- The collector achieves at least 90% slot coverage over 7 days, within quota.
- The tariff engine passes every boundary test.
- The nowcast reproduces the worked example and publishes a backtest.
- The dashboard shows only traceable numbers with ranges, plus data health.
- No legacy revenue artefacts (AED/hr, run rate from snapshots) remain anywhere.
</definition_of_done>

</prompt>
