# HONESTY.md

FlowGuard is split into a **real forecasting layer** and a **simulated routing layer**.
This file states exactly what is real, what is simulated, and what we do not claim.

## Real

- **Hong Kong A&E waiting-time data.** Pulled from the Hospital Authority open data
  feed (`https://www.ha.org.hk/opendata/aed/aedwtdata2-en.json`) and the
  DATA.GOV.HK historical archive.
- **Hospital names** (18 public A&E departments).
- **Historical wait-time snapshots.** ~7 months at 15-minute cadence
  (2025-10-13 → 2026-05-11), ~358k hospital-snapshots, in
  `data/raw/ae_history_detailed.csv`.
- **Forecasting pipeline.** Trained on the real historical data
  (`scripts/train_ae_forecast_pipeline.py`). LSTM / GRU / BiLSTM sequence models,
  plus dedicated per-hospital models.
- **Live inference.** `scripts/realtime_inference.py` pulls the live feed +
  recent archive tail, applies the identical normalization/feature pipeline, and
  forecasts per hospital. Output: `data/processed/predictions/latest.json`.
- **Baselines and metrics.** Every model is reported against a naive persistence
  baseline (assume the current value holds). MAE, RMSE, pressure-state accuracy.

## Simulated (Layer 2 — routing only)

- Ambulance locations, availability, and movement.
- Emergency calls and patient severity.
- Hospital occupancy, bed availability, staff availability.
- Ambulance offload delay and discharge bottlenecks.

## Not claimed

- We do not dispatch real ambulances or use live ambulance GPS.
- We do not use live emergency-call feeds.
- We do not predict true hospital occupancy (no real occupancy data exists in the
  feed). We forecast an **ED pressure state** derived from wait times.
- We do not make clinical triage decisions or claim to reduce mortality.
- We do not replace dispatchers, clinicians, or hospital command centres.

## Forecasting specifics and caveats

- **Target:** `t3p95_minutes` — the 95th-percentile wait for semi-urgent
  (triage category 3) cases. Used as an ED-pressure proxy, NOT occupancy.
- **Pressure states:** low ≤30 min, moderate ≤60, high ≤120, critical >120.
- **"critical" is rare in this data window** (~0.1% of rows; wait times rarely
  exceed 120 min in the sampled period), so the model has very few critical
  examples to learn from. The active, well-predicted states are low/moderate/high.
- **Seasonal gap:** the historical archive lags the live feed by ~1 month
  (training ends 2026-05-11; live inference runs on the current feed). Diurnal and
  weekly patterns transfer, but this is a known distribution gap.
- **Confidence intervals** on live forecasts are empirical (±1.96 × validation
  residual std), not calibrated probabilistic guarantees.
- All reported gains are on a single multi-month window — a strong
  proof-of-concept, not a seasonally cross-validated production guarantee.
