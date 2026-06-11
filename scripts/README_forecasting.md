# FlowGuard — Layer 1: ED pressure forecasting & live inference

Three scripts make up the real, data-driven core of FlowGuard.

```
fetch_ae_history.py   # fetch historical A&E snapshots (training data)
train_forecast_models.py   # train forecasters (global + per-hospital)
predict_live.py           # serve live per-hospital forecasts -> JSON
```

All wait-time data is real (HK Hospital Authority). See `../HONESTY.md`.

---

## 1. Fetch historical data

```bash
# Full window, parallel download, append+dedupe into the training CSV.
python scripts/fetch_ae_history.py \
    --start 20251014 --output data/raw/ae_history_detailed.csv --append --workers 24
```

- `--end` defaults to **today**; the request window is chunked monthly and the
  trailing chunk retries with a shrinking end date (the archive lags ~1 day, so
  "today" 400s — the retry recovers everything that IS archived).
- `--append` de-duplicates on `(source_update_time, hospital)`.
- Current dataset: ~358k+ rows, 18 hospitals, 15-min cadence, Oct 2025 → ~Jun 2026.

## 2. Train

```bash
# Global benchmark across horizons (15m / 1h / 2h / 3h) with the GRU:
python scripts/train_forecast_models.py --models gru --horizons 1 4 8 12

# Per-hospital serving models (1h / 2h / 3h):
python scripts/train_forecast_models.py \
    --per-hospital --per-hospital-model gru --skip-global --horizons 4 8 12
```

Key design points:
- **Horizons** are in 15-min steps: `1`=+15m, `4`=+1h, `8`=+2h, `12`=+3h.
- **Regular grid + gap handling**: each hospital is resampled to a clean 15-min
  grid; short gaps are forward-filled; sequences never cross long gaps.
- **Features** (26): wait-time channels, lags (15/30/60m), rolling mean/max/slope
  at 1h and 3h scales, hour and hour×day-of-week seasonal baselines,
  contemporaneous system-wide pressure, cyclical time features. A learned
  **hospital embedding** in the global model.
- **Honest baseline**: every model is scored against naive persistence (assume the
  current value holds). Metrics: MAE, RMSE, pressure-state accuracy, macro-F1.
- **Outputs** under `data/processed/ae_forecast_outputs/<horizon>/`: model
  checkpoints (`models/*.pt`, `models/per_hospital/*.pt`), metrics CSV/JSON,
  loss / prediction / confusion plots. `seasonal_baselines.json` and
  `pipeline_metadata.json` at the root.
- Each checkpoint is **self-describing**: it stores feature list, scalers,
  hospital map, and the validation residual std (for live confidence intervals).

## 2b. Train boosted trees

```bash
# Delta-first boosted-tree benchmark on the same 1h / 3h targets:
python scripts/train_boosted_tree_models.py --horizons 4 12
```

What this path changes:
- Reuses the **same preprocessing and evaluation metrics** as the neural models.
- Uses the **final engineered step** of each valid sequence as a tabular row.
- Adds explicit **delta features** for every wait-time channel:
  - `*_delta_15m`
  - `*_delta_30m`
- Predicts the **future delta by default** (`future wait - current wait`), then
  reconstructs the absolute forecast for MAE / state metrics.

How we test it:
- We keep the same **chronological train / validation / test split** as the
  neural pipeline for apples-to-apples comparison.
- We still score against the **naive persistence baseline**.
- We export both **overall metrics** and **per-hospital metrics** so we can see
  where the tree helps and where it struggles.

Outputs under `data/processed/boosted_tree_outputs/<horizon>/`:
- `model_metrics.csv|json`: overall MAE / RMSE / state accuracy / direction accuracy
- `per_hospital_metrics.csv|json`: same metrics split by hospital
- `test_predictions.csv`: row-level actual vs prediction, including:
  - `actual_delta_minutes`
  - `predicted_delta_minutes`
  - `delta_error_minutes`
- `models/hist_gradient_boosting.pkl`: model + metadata
- `plots/`: predicted-vs-actual, confusion matrix, per-hospital MAE chart

## 2c. Train recall-focused boosted trees

```bash
# Separate variant tuned to catch rise/fall events more aggressively:
python scripts/train_boosted_tree_recall_models.py --horizons 4 12
```

What changes versus the base boosted tree:
- The original model is preserved and can be archived under a versioned folder.
- This new variant trains a **direction classifier** first:
  - `fall`
  - `no_change`
  - `rise`
- It then trains separate **magnitude regressors** for rises and falls.
- Rise and fall events get **heavier training weights**, and their probabilities
  can be boosted slightly at decision time to improve recall.

Outputs stay the same shape as the base boosted tree:
- `model_metrics.csv|json`
- `per_hospital_metrics.csv|json`
- `test_predictions.csv`
- model artifact under `models/`
- plots under `plots/`

Default output folder:
- `data/processed/boosted_tree_recall_outputs/`

## 3. Live per-hospital inference

```bash
# One-shot: pulls live feed + recent archive tail, forecasts per hospital.
python scripts/predict_live.py --horizons 4 12

# Continuous serving (every 15 min):
python scripts/predict_live.py --horizons 4 12 --loop --interval 900
```

- Uses **per-hospital models** by default (`--scope auto`), falling back to the
  global model where a per-hospital model is missing.
- Rebuilds the **identical** feature pipeline used in training, and reuses the
  training-time `seasonal_baselines.json` so live features match the scaler.
- Writes `data/processed/predictions/latest.json` (frontend-ready), a timestamped
  copy, and `latest_predictions.csv`.

### Output shape (`latest.json`)

```json
{
  "generated_at_utc": "...",
  "source_update_time": "6/6/2026 7:15PM",
  "target": "t3p95_minutes",
  "horizons": ["1h", "3h"],
  "system": { "mean_current_minutes": 47.0, "mean_forecast_1h_minutes": 49.5 },
  "hospitals": [
    {
      "hospital": "Queen Mary Hospital",
      "current": { "minutes": 57.0, "state": "moderate", "as_of": "..." },
      "forecasts": {
        "1h": { "predicted_minutes": 63.2, "predicted_state": "moderate",
                 "delta_vs_now_minutes": 6.2, "trend": "rising",
                 "ci95_lower_minutes": 50.1, "ci95_upper_minutes": 76.3,
                 "confidence": "high" }
      },
      "model": "per_hospital_gru"
    }
  ]
}
```

## 4. Serve to the frontend

The FastAPI backend exposes the latest forecast:

```
GET /forecast                 # full payload
GET /forecast/hospitals       # list of hospital names + freshness
GET /forecast/{hospital}      # one hospital's current + forecasts
```

Run inference on a schedule (cron or `--loop`) to keep `latest.json` fresh.
