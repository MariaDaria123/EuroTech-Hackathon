# FlowGuard — Backend Handoff & Inference Context

Read `CLAUDE.md` (project rules) and `HONESTY.md` (what's real vs simulated) first.
This file is a fast-start for a session building the **backend** that serves the
Layer-1 forecasts to the frontend. **The forecasting/inference layer is done and
verified; the backend does not exist yet.**

> Honesty rule (enforced): call the output **"ED / A&E pressure state"**, never
> "hospital occupancy". The wait-time data is real; routing (Layer 2) is simulated.

---

## 1. TL;DR — what exists

- **Data (real):** `data/raw/ae_history_detailed.csv` — ~358k hospital-snapshots,
  18 HK hospitals, 15-min cadence, ~2025-10 → 2026-06. *(gitignored, local only)*
- **Live feed:** `https://www.ha.org.hk/opendata/aed/aedwtdata2-en.json`
- **4 trained models** in `data/processed/model_registry/` (see §3).
- **Inference script:** `scripts/predict_live.py` — fetches the live feed (or a
  local file), rebuilds the exact training features, runs per-hospital forecasts,
  writes `data/processed/predictions/latest.json` (+ flat records).
  → **Serves the regression (minutes) models today. The direction models are
  trained + inference-verified but NOT yet wired into `predict_live.py`** (§6).
- **Target metric:** `t3p95_minutes` (95th-pct wait, semi-urgent/cat-3) as the ED
  pressure proxy. Pressure states: `low ≤30, moderate ≤60, high ≤120, critical >120`.

**The backend's job:** wrap inference output in an API the frontend can poll.
Recommended: serve **predicted minutes** (from a delta model) **+ direction signal**
(`rise/no_change/fall` + probabilities, from a direction model) per hospital per horizon.

---

## 2. Repo map (forecasting layer)

| File | Role |
|---|---|
| `scripts/train_forecast_models.py` | GRU/LSTM/BiLSTM training **and the shared feature pipeline** used by inference. Supports `--objective regression` (minutes) and `--objective direction` (3-class). Defines `SequenceRegressor`, `prepare_from_frame`, `build_feature_cols`, `build_tree_feature_cols`, `add_wait_delta_features`, `add_seasonal_delta`, `engineer_for_horizon`, `DIR_LABELS`, `direction_class`, `boost_rise_proba`, `direction_metrics`. |
| `scripts/train_boosted_tree_models.py` | Boosted-tree **delta regressor** (minutes). |
| `scripts/train_boosted_tree_recall_models.py` | Boosted-tree **directional** model (classifier + rise/fall magnitude regressors). |
| `scripts/predict_live.py` | **Live inference / serving.** Family-aware (RNN `.pt` + boosted-tree `.pkl`), delta reconstruction, offline mode. |
| `scripts/fetch_ae_live.py` | Live feed fetch + normalization. `fetch_snapshot(timeout, api_url)`, `load_snapshot_file(path)`, `normalize_payload`, `parse_wait_minutes`. |
| `scripts/fetch_ae_history.py` | Historical archive fetch. |
| `data/raw/sample_live.json` | Offline test fixture (a saved live snapshot). *(gitignored)* |
| `data/processed/predictions/latest.json` | Current output contract (the file the backend should serve). |

`backend/` exists with a `.venv` but no app yet. `frontend/` is a separate Next.js app
(see `frontend/app/figma/`).

---

## 3. The models (all in `data/processed/model_registry/<name>/<horizon>/models/`)

Horizons trained: **1h** (`--horizons 4`) and **3h** (`--horizons 12`) — steps × 15 min.
All use the **same 40-feature `tree_delta` vector** (28 base engineered + 12 wait-delta)
and a hospital embedding/one-hot. `lookback = 8` (2h of history).

### Regression models → predicted wait **minutes** (for the dashboard number)
| Registry | File | Type | target_mode |
|---|---|---|---|
| `gru_delta_v1` | `gru.pt` | GRU (torch) | `delta` (predict Δ, reconstruct = current+Δ) |
| `boosted_tree_delta_v1` | `hist_gradient_boosting.pkl` | HistGradientBoosting | `delta` |

MAE: GRU 1h **6.80** (+31% vs naive), 3h **7.18** (+41%). Tree ≈ identical.

### Direction models → `rise / no_change / fall` + **probabilities** (the priority signal)
Tuned for: **change detection (honest) → rise recall → fall recall** (rise weighted above fall).
Class weights rise=1.8, fall=1.1, no_change=1.3; **rise_decision_boost=1.5** (inference-time knob).
Move band = **±5 min** on t3p95.

| Registry | File | Type |
|---|---|---|
| `gru_dir_v1` | `gru.pt` (`n_outputs=3`, `target_mode="direction"`) | GRU classifier — **best rise recall** |
| `boosted_tree_dir_v1` | `hist_gradient_boosting_directional.pkl` (`target_mode="directional_delta"`) | classifier + rise/fall magnitude regressors (also yields minutes) |

**Direction test metrics (band=±5):**
| Model | Hz | Change recall | Rise recall | Fall recall | Dir acc | No-change recall | Rise prec |
|---|---|---|---|---|---|---|---|
| gru_dir | 1h | 0.855 | **0.782** | 0.696 | 0.632 | 0.493 | 0.524 |
| gru_dir | 3h | 0.890 | **0.825** | 0.780 | 0.683 | 0.473 | 0.610 |
| tree_dir | 1h | 0.836 | 0.746 | 0.704 | 0.641 | 0.530 | 0.540 |
| tree_dir | 3h | 0.877 | 0.799 | 0.788 | 0.686 | 0.496 | 0.624 |

Not gamed: balanced-change-accuracy ≈0.68 (random=0.50). `rise_decision_boost` trades rise
recall vs false alarms **without retraining** (1.0 ≈ recall 0.73 / 1.5 default ≈ 0.83 / 2.0 ≈ 0.88 at 3h).

### Shared artifacts (per registry dir)
- `seasonal_baselines.json` — diurnal priors. **Only `gru_delta_v1` and the `*_dir`/`*_delta` GRU
  runs wrote one; the boosted-tree dirs do NOT.** Pass the shared one via `--baselines-file`
  (see §5). All four were trained on the same CSV, so the baselines are interchangeable.
- `pipeline_metadata.json`, `all_horizons_metrics.{csv,json}`, per-horizon `model_metrics.json`.

---

## 4. Feature pipeline (must be identical train ↔ serve — it already is)

`prepare_from_frame(raw, target)` → 15-min grid per hospital, short-gap ffill (≤2 steps),
time + engineered features. Then `add_wait_delta_features` (12 Δ cols) and, per horizon,
`add_seasonal_delta` / `add_window_seasonal_delta` (diurnal expected-change). Seasonal
priors are loaded from `seasonal_baselines.json` (smooth, full-data) — not recomputed from
the short live window.

Live JSON fields → schema: `hospName, t1wt, manageT1case, t2wt, manageT2case, t3p50, t3p95,
t45p50, t45p95`, root `updateTime`. Wait strings ("0 minute", "less than 15 minutes",
"4.5 hours", "N/A", "Managing multiple resuscitation cases") are parsed by
`fetch_ae_live.parse_wait_minutes` (N/A & resuscitation → None).

---

## 5. How to run inference TODAY (regression / minutes)

```bash
# GRU delta (predicted minutes), 1h + 3h — LIVE (hits the HA API):
python scripts/predict_live.py \
  --models-dir data/processed/model_registry/gru_delta_v1 \
  --horizons 4 12 \
  --flat-out data/processed/predictions/gru_flat.json

# Boosted tree delta — needs the shared baselines (it has none of its own):
python scripts/predict_live.py \
  --models-dir data/processed/model_registry/boosted_tree_delta_v1 \
  --baselines-file data/processed/model_registry/gru_delta_v1/seasonal_baselines.json \
  --horizons 4 12

# OFFLINE (no internet, for dev/CI) — seed history from CSV + replay a saved snapshot:
python scripts/predict_live.py \
  --models-dir data/processed/model_registry/gru_delta_v1 \
  --history-csv data/raw/ae_history_detailed.csv \
  --live-json-file data/raw/sample_live.json \
  --horizons 4 12
```
Writes `data/processed/predictions/latest.json` (+ timestamped copy + `latest_predictions.csv`,
+ `--flat-out` list). `--loop --interval 900` keeps serving every 15 min.

### Output schema (`latest.json`) — the current frontend contract
Top-level: `generated_at_utc, source_update_time, target, horizons, state_labels, is_live,
live_source, context_seed, freshness, summary, system, hospitals`.
Each `hospitals[i]`: `{hospital, current:{minutes,state,as_of,anchor_lag_minutes},
forecasts:{ "1h":{predicted_minutes,predicted_state,delta_vs_now_minutes,trend,
ci95_lower_minutes,ci95_upper_minutes,confidence}, "3h":{...} }, model}`.
Flat records (`--flat-out`): one per (hospital,horizon) with
`hospital, source_update_time, target, prediction_horizon, current_value_minutes,
predicted_value_minutes, current_pressure_state, predicted_pressure_state, model_name,
model_path, is_live`.

---

## 6. ⚠️ Direction models are NOT yet wired into `predict_live.py`

`predict_live.py` currently loads **regression** families only (`load_checkpoint` builds a
`SequenceRegressor` with default `n_outputs=1`; `load_tree_checkpoint` expects `ck["model"]`).
The direction checkpoints differ (`n_outputs=3` / `direction_classifier`+regressors).

**First backend/inference task:** add a direction path. Verified loading + prediction recipe
(this ran clean on historical windows — 0 malformed probability vectors):

```python
# ---- Directional GRU (gru_dir_v1/<hz>/models/gru.pt) ----
import torch, numpy as np
from train_forecast_models import SequenceRegressor, boost_rise_proba, add_wait_delta_features
import predict_live as pl   # reuse add_window_seasonal_delta, apply_seasonal_baselines, latest_window

ck = torch.load(path, map_location="cpu", weights_only=False)
m = SequenceRegressor(ck["n_cont_features"], ck["n_hospitals"], ck["model_type"],
                      hidden_size=ck["hidden_size"], n_outputs=ck["n_outputs"])     # n_outputs=3 !
m.load_state_dict(ck["model_state_dict"]); m.eval()
# window = contiguous lookback window per hospital (pl.latest_window); add per-horizon seasonal:
win = pl.add_window_seasonal_delta(window, hospital, ck["target"], ck["horizon"], baselines)
feats = win[ck["feature_cols"]].to_numpy(np.float32)
Xs = (feats - np.asarray(ck["feature_scaler_mean"],np.float32)) / np.asarray(ck["feature_scaler_scale"],np.float32)
hidx = ck["hospital_to_id"].get(hospital, 0)
logits = m(torch.tensor(Xs[None]), torch.tensor([hidx]))
proba = boost_rise_proba(torch.softmax(logits,-1).numpy(), ck["rise_decision_boost"])[0]
direction = ck["dir_labels"][int(proba.argmax())]   # ['fall','no_change','rise']
# -> {"direction": direction, "fall_prob": proba[0], "no_change_prob": proba[1], "rise_prob": proba[2]}

# ---- Directional Boosted Tree (boosted_tree_dir_v1/<hz>/models/*_directional.pkl) ----
import pickle
t = pickle.load(open(pkl_path,"rb"))   # keys: direction_classifier, rise_regressor, fall_regressor, base_feature_cols, ...
last = win[t["base_feature_cols"]].to_numpy(np.float32)[-1]
oh = np.zeros(len(t["hospital_to_id"]),np.float32); oh[int(t["hospital_to_id"][hospital])] = 1.0
x = np.concatenate([last, oh])[None]
proba = boost_rise_proba(t["direction_classifier"].predict_proba(x),
                         t["rise_decision_boost"], t["fall_decision_boost"])[0]
# magnitude (optional minutes): if rise -> current + max(band, rise_regressor.predict(x)); fall -> current - ...
```

The clean approach: extend `predict_live.run_once` so each horizon's `forecasts[hz]` gains
`direction`, `rise_prob`, `fall_prob`, `no_change_prob` from a direction model, alongside the
existing `predicted_minutes` from a delta model. `boost_rise_proba` lives in
`train_forecast_models.py`; `latest_window` / `add_window_seasonal_delta` /
`apply_seasonal_baselines` live in `predict_live.py`.

---

## 7. Gotchas / non-obvious

- **Archive lag:** the public *archive* trails the live feed; on a cold start, `predict_live`
  anchors each hospital on its most recent **contiguous** window (`latest_window`), reported via
  `freshness.median_anchor_lag_minutes`. For true current-minute anchoring, accumulate live
  history with `fetch_ae_live.py --loop` and pass `--live-csv`, or use `--history-csv`.
- **`is_live`** = false when `--live-json-file` is used (offline replay); true only for the real API.
- **Data files are gitignored** (`data/raw/*`, `data/processed/*`). Models + CSV live locally; a
  fresh clone must retrain or copy them. Don't assume they're in git.
- **Per-hospital RNN models** exist only for some delta horizons; `--scope auto` falls back to the
  global model. Direction models are global-only.
- **Retrain commands** (reproducibility): direction GRU →
  `python scripts/train_forecast_models.py --objective direction --models gru --feature-set tree_delta --horizons 4 12 --rise-weight 1.8 --fall-weight 1.1 --nochange-weight 1.3 --rise-decision-boost 1.5 --outdir data/processed/model_registry/gru_dir_v1`;
  direction tree →
  `python scripts/train_boosted_tree_recall_models.py --horizons 4 12 --rise-weight 1.8 --fall-weight 1.1 --nochange-weight 1.3 --rise-decision-boost 1.5 --fall-decision-boost 1.0 --outdir data/processed/model_registry/boosted_tree_dir_v1`.

---

## 8. Suggested backend shape (not built yet)

1. A scheduled job runs `predict_live` (delta model) every ~15 min → `latest.json`; add the
   direction fields per §6 (or run a second pass with a `*_dir` model and merge).
2. A read API (FastAPI in `backend/`) serves the merged JSON: `GET /pressure/latest`
   (all hospitals, all horizons), maybe `GET /pressure/{hospital}`.
3. Frontend polls that endpoint. Keep the `latest.json` field names stable — the frontend
   contract is already shaped around them.
4. Expose `rise_decision_boost` as a "surge sensitivity" setting if desired (inference-time, no retrain).

Per-hospital pick guidance for the demo: **`gru_dir_v1`** for the rise/fall signal (best rise
recall), **`gru_delta_v1`** for the predicted-minutes number. Quote **+3h** metrics — they're strongest.
