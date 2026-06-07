# HONESTY.md

FlowGuard is split into a **real forecasting layer** and a **simulated routing layer**.  
This file states exactly what is real, what is simulated, and what we do not claim.

---

## What is real

### Data
- **HK A&E wait-time records.** 8 months of Hospital Authority A&E data (Oct 2025 → Jun 2026), pulled from the HA open data feed (`https://www.ha.org.hk/opendata/aed/aedwtdata2-en.json`) and the DATA.GOV.HK historical archive. ~400k hospital-snapshots, 18 public A&E departments, 15-minute cadence.
- **Hospital names and locations.** All 18 public A&E departments in Hong Kong.

### Models
- **Forecasting pipeline.** Trained on real historical data. LSTM / GRU sequence models plus histogram gradient boosting (scikit-learn). Target: `t3p95_minutes` — the 95th-percentile wait for semi-urgent (triage category 3) cases.
- **Validation metrics.** Every model is reported against a naive persistence baseline. Validation residual std: GRU ~9.6 min at 1h horizon.
- **Model selection.** At inference time the backend compares GRU vs boosted tree per hospital per horizon and serves the lower-error model.

### Inference
- **Historical replay.** The demo replays the real historical CSV one 15-minute snapshot at a time. The GRU model runs on the real feature window ending at each snapshot. Forecasts are genuine model outputs, not look-up values.
- **Forecast horizons.** +1h (recomputed every 2 replay steps) and +3h (every 4 replay steps). Cached between runs.

### Frontend
- All pressure states, wait times, forecast numbers, trend arrows, and confidence intervals shown in the dashboard come from real data and real model outputs.

---

## What is simulated (Layer 2 — routing only)

The routing simulation layer is a **demo module**, not a real dispatch system. None of the following is real:

- Ambulance locations, movement, and availability
- Emergency call locations and patient severity
- Hospital occupancy, bed availability, and staff levels
- Ambulance offload delay and discharge bottlenecks

These stubs are preserved in `frontend/app/figma/data/hkData.ts` for future routing work but are **not rendered** in the current dashboard.

---

## What we do not claim

- We do not dispatch real ambulances or use live ambulance GPS.
- We do not use live emergency-call feeds.
- We do not predict true hospital occupancy — the feed does not contain occupancy data. We forecast an **ED pressure state** derived from wait times.
- We do not make clinical triage decisions.
- We do not claim to reduce mortality.
- We do not replace emergency dispatchers, clinicians, or hospital command centres.

---

## Forecasting caveats

- **Target:** `t3p95_minutes` is a proxy for ED pressure, not a direct measure of occupancy or capacity.
- **Pressure states:** `low` ≤ 30 min · `moderate` ≤ 60 · `high` ≤ 120 · `critical` > 120.
- **Critical is rare.** In the training window, fewer than 0.1% of rows exceed 120 min. The model has limited critical examples and performs best on low/moderate/high states.
- **Confidence intervals** are empirical (±1.28 × validation residual std), not calibrated probabilistic guarantees.
- **Seasonal gap.** Training ends June 2026. Diurnal and weekly patterns transfer across the replay window, but this is a single multi-month validation, not a seasonally cross-validated production system.
- **Demo mode.** The current deployment replays historical data. The forecast is a real GRU inference on the real feature window, but the "current" values are historical snapshots, not a live feed.
