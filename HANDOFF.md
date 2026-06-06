# FlowGuard — Project Handoff

Read `CLAUDE.md` (project rules) and `HONESTY.md` (what's real vs simulated) before anything.

---

## Quick start

```bash
./run.sh              # starts replay loop + backend + frontend on :3000
# or pass a custom start time:
./run.sh "9/4/2026 8:00AM"
```

Three processes:
| Process | Command | Port / Log |
|---|---|---|
| Historical replay | `scripts/replay_history.py` | `/tmp/flowguard_replay.log` |
| Backend API | `uvicorn app.main:app` | :8000 |
| Frontend | `next dev` | :3000 |

---

## What is real vs simulated

- **Real:** HK Hospital Authority A&E wait-time data (live feed + 8-month history). Forecasting models trained on this data. All pressure states and forecast numbers.
- **Simulated / placeholder:** Ambulance locations, emergency incidents, routing assignments. These are preserved in `hkData.ts` for future Layer-2 routing work but are NOT rendered on the current dashboard.

---

## Repo map

```
scripts/
  predict_live.py       — live inference (GRU+BT comparison, CI80, model selection per hospital)
  replay_history.py     — historical replay loop: walks CSV one 15-min step at a time
  train_forecast_models.py   — GRU/LSTM training + shared feature pipeline
  train_boosted_tree_models.py   — BT delta regressor
  train_boosted_tree_recall_models.py — BT directional model
  fetch_ae_live.py      — live HA feed fetch + normalize
  fetch_ae_history.py   — archive fetch

backend/app/main.py     — FastAPI: GET /health, GET /forecast (reads latest.json)
frontend/app/figma/
  components/
    Dashboard.tsx        — root layout: TopNav + LeftSidebar + HKMapPanel + BottomPanel
    TopNav.tsx           — shows simulated/replay timestamp, not wall clock
    LeftSidebar.tsx      — hospital list, rise/fall direction, details on expand
    HKMapPanel.tsx       — Leaflet map: pressure heatmap + hospital markers + cards
    BottomPanel.tsx      — system-level pressure summary (real data)
  hooks/useForecast.ts   — polls /forecast every 30s, detects new inference, triggers flash
  data/hospitalLocations.ts  — lat/lng for all 18 HA A&E hospitals
  data/hkData.ts         — static ambulances + incidents (NOT rendered, kept for Layer 2)
```

---

## Model registry

All models in `data/processed/model_registry/<name>/<horizon>/models/`.
Horizons: **1h** (4 × 15 min steps) and **3h** (12 × 15 min steps).

### Regression — predicted wait minutes
| Registry | File | val_residual_std (1h / 3h) |
|---|---|---|
| `gru_delta_v1` | `gru.pt` | **9.64 / 10.25** ← used (lower std) |
| `boosted_tree_delta_v1` | `hist_gradient_boosting.pkl` | 9.80 / 10.44 |

`predict_live.py` runs BOTH via `--compare-dir` and picks the lower-std model per hospital per horizon. Currently GRU wins for all hospitals.

### Direction — rise / no_change / fall + probabilities
| Registry | File | Rise recall 1h / 3h |
|---|---|---|
| `gru_dir_v1` | `gru.pt` (`n_outputs=3`) | **0.782 / 0.825** ← best |
| `boosted_tree_dir_v1` | `*_directional.pkl` | 0.746 / 0.799 |

**Direction models are NOT yet wired into `predict_live.py` or the frontend.** The "trend" field in `latest.json` is derived from the delta forecast (`rising` if predicted > current + 2 min), not from the direction classifier. See §6 of the original backend handoff (below) for the loading recipe.

Confidence interval: **80% CI** (z = 1.28), fields `ci80_lower_minutes` / `ci80_upper_minutes`.

---

## latest.json contract

```jsonc
{
  "generated_at_utc": "...",
  "source_update_time": "9/4/2026 7:00AM",     // historical data timestamp
  "replay_simulated_time": "9/4/2026 07:00",   // shown in TopNav (REPLAY mode)
  "is_live": false,
  "live_source": "historical-replay",           // or "ha-realtime-api"
  "horizons": ["1h", "3h"],
  "hospitals": [{
    "hospital": "Queen Elizabeth Hospital",
    "current": { "minutes": 31.0, "state": "moderate", "as_of": "...", "anchor_lag_minutes": 0 },
    "forecasts": {
      "1h": {
        "predicted_minutes": 38.5,
        "predicted_state": "moderate",
        "delta_vs_now_minutes": 7.5,
        "trend": "rising",                      // derived from delta, not direction model
        "ci80_lower_minutes": 26.2,
        "ci80_upper_minutes": 50.8,
        "confidence": "medium",
        "model_chosen": "global_gru_delta",
        "model_chosen_std": 9.642,
        "model_alt": "global_hist_gradient_boosting_delta",
        "model_alt_std": 9.8
      }
    },
    "model": "global_gru_delta"
  }]
}
```

---

## How to run inference

### Historical replay (current default, no internet needed)
```bash
python scripts/replay_history.py \
  --start "9/4/2026 7:00AM" \
  --interval 180              # 3-min real-time = 15-min historical step
```

Start dates use D/M/YYYY format. The CSV covers 2025-10-13 → 2026-06-05 (236 days).
Good demo windows:
- `9/4/2026 7:00AM` — morning dip → afternoon rise → evening peak (72m at 18:30)
- `1/1/2026 10:00AM` — New Year's Day (busy)

### Live inference (real HA API, requires internet)
```bash
python scripts/predict_live.py \
  --models-dir     data/processed/model_registry/gru_delta_v1 \
  --compare-dir    data/processed/model_registry/boosted_tree_delta_v1 \
  --baselines-file data/processed/ae_forecast_outputs/seasonal_baselines.json \
  --horizons 4 12 \
  --history-csv    data/raw/ae_history_detailed.csv \
  --loop --interval 300
```

Switch `run.sh` to use `predict_live.py` instead of `replay_history.py` for live mode.

---

## Frontend feature flags

In `HKMapPanel.tsx`:
```typescript
const STREET_VIEW_ENABLED = false;  // set true to re-enable street view
```

Street view (Leaflet dot markers + slide-up panel) is preserved in code but dormant.
The images used are Unsplash stock photos — not real HK street data.
Ambulance + incident layers: data in `hkData.ts`, rendering commented in `HKMapPanel.tsx`.

---

## Pressure thresholds

`t3p95_minutes` (95th-pct wait, triage cat-3, semi-urgent):
- `low`: < 30 min
- `moderate`: 30–60 min
- `high`: 60–120 min
- `critical`: > 120 min

---

## Next priorities

1. **Wire direction models** into inference output — adds `rise_prob`, `fall_prob`, `no_change_prob` per horizon (the data to make the rise/fall trend more trustworthy). See §6 of original backend handoff below.
2. **Layer 2 — routing simulation** — `hkData.ts` already has ambulance + incident stubs; connect to real pressure states and run the cost-function routing comparison.
3. **Live mode** — swap `replay_history.py` for `predict_live.py` in `run.sh`; the frontend already handles both modes (shows "LIVE" vs "REPLAY" badge).

---

## Original backend handoff (preserved)

> Read `CLAUDE.md` (project rules) and `HONESTY.md` first.
> This file is a fast-start for a session building the **backend** serving Layer-1 forecasts.

### TL;DR — what existed at initial handoff

- **Data (real):** `data/raw/ae_history_detailed.csv` — ~358k hospital-snapshots, 18 HK hospitals, 15-min cadence, ~2025-10 → 2026-06. *(gitignored, local only)*
- **Live feed:** `https://www.ha.org.hk/opendata/aed/aedwtdata2-en.json`
- **4 trained models** in `data/processed/model_registry/` (see model registry above).
- **Target metric:** `t3p95_minutes`. Pressure states: `low ≤30, moderate ≤60, high ≤120, critical >120`.

### Feature pipeline

`prepare_from_frame(raw, target)` → 15-min grid per hospital, short-gap ffill (≤2 steps), time + engineered features. Then `add_wait_delta_features` (12 Δ cols) and per-horizon `add_seasonal_delta`. Seasonal priors from `seasonal_baselines.json`. Live JSON parsed by `fetch_ae_live.parse_wait_minutes`.

### Direction model loading recipe (for next session)

```python
# Directional GRU (gru_dir_v1/<hz>/models/gru.pt)
import torch, numpy as np
from train_forecast_models import SequenceRegressor, boost_rise_proba
import predict_live as pl

ck = torch.load(path, map_location="cpu", weights_only=False)
m = SequenceRegressor(ck["n_cont_features"], ck["n_hospitals"], ck["model_type"],
                      hidden_size=ck["hidden_size"], n_outputs=ck["n_outputs"])  # n_outputs=3
m.load_state_dict(ck["model_state_dict"]); m.eval()
win = pl.add_window_seasonal_delta(window, hospital, ck["target"], ck["horizon"], baselines)
feats = win[ck["feature_cols"]].to_numpy(np.float32)
Xs = (feats - np.asarray(ck["feature_scaler_mean"], np.float32)) / np.asarray(ck["feature_scaler_scale"], np.float32)
logits = m(torch.tensor(Xs[None]), torch.tensor([ck["hospital_to_id"].get(hospital, 0)]))
proba = boost_rise_proba(torch.softmax(logits, -1).numpy(), ck["rise_decision_boost"])[0]
direction = ck["dir_labels"][int(proba.argmax())]  # 'fall', 'no_change', or 'rise'

# Directional Boosted Tree (boosted_tree_dir_v1/<hz>/models/*_directional.pkl)
import pickle
t = pickle.load(open(pkl_path, "rb"))
last = win[t["base_feature_cols"]].to_numpy(np.float32)[-1]
oh = np.zeros(len(t["hospital_to_id"]), np.float32)
oh[int(t["hospital_to_id"][hospital])] = 1.0
x = np.concatenate([last, oh])[None]
proba = boost_rise_proba(t["direction_classifier"].predict_proba(x),
                         t["rise_decision_boost"], t["fall_decision_boost"])[0]
```

### Gotchas

- **Archive lag:** on a cold start, `predict_live` anchors each hospital on its most recent contiguous window (`latest_window`). Pass `--live-csv` for true current-minute anchoring.
- **`is_live`** = false when `--live-json-file` or `--history-csv` replay is used; true only for the real HA API.
- **Data files are gitignored** (`data/raw/*`, `data/processed/*`). Model artifacts in `model_registry/` ARE tracked in git (committed in `0259b11`).
- **Baselines:** `seasonal_baselines.json` was written only by `gru_delta_v1`. Pass via `--baselines-file` for other model dirs.

### Retrain commands

```bash
# Direction GRU
python scripts/train_forecast_models.py \
  --objective direction --models gru --feature-set tree_delta \
  --horizons 4 12 --rise-weight 1.8 --fall-weight 1.1 --nochange-weight 1.3 \
  --rise-decision-boost 1.5 --outdir data/processed/model_registry/gru_dir_v1

# Direction BT
python scripts/train_boosted_tree_recall_models.py \
  --horizons 4 12 --rise-weight 1.8 --fall-weight 1.1 --nochange-weight 1.3 \
  --rise-decision-boost 1.5 --fall-decision-boost 1.0 \
  --outdir data/processed/model_registry/boosted_tree_dir_v1
```
