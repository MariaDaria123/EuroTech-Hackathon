# Repository Structure

A quick guide for judges and contributors to navigate the codebase.

---

## Architecture overview

```
Browser (Next.js)
    │  polls /forecast every 30 s
    ▼
FastAPI backend (port 8000)
    │  reads in-memory replay state
    ▼
Replay state (in-process)
    │  background thread advances 1 step / REPLAY_INTERVAL s
    │  ML executor: GRU inference every 2 steps (1h) and 4 steps (3h)
    ▼
ae_history_detailed.csv  ←  18 HK hospitals, 15-min cadence, Oct 2025–Jun 2026
GRU model (gru_delta_v1)  ←  trained on same CSV
BT model  (boosted_tree_delta_v1)  ←  trained on same CSV
```

**Layer 1 (implemented and running):** ED pressure forecasting from real data.  
**Layer 2 (stubbed):** Ambulance routing simulation — logic exists, rendering disabled pending real dispatch data.

---

## Directory map

```
EuroTech-Hackathon/
│
├── backend/
│   ├── app/
│   │   └── main.py              ← Single-file FastAPI server.
│   │                               Loads CSV at startup, runs GRU inference in
│   │                               background thread, serves /forecast endpoint.
│   └── requirements.txt
│
├── frontend/
│   ├── app/
│   │   ├── layout.tsx            ← Root layout (no Google Fonts dependency)
│   │   ├── globals.css           ← Base styles, overflow:hidden for cross-OS layout
│   │   └── figma/
│   │       ├── components/
│   │       │   ├── Dashboard.tsx       ← Root layout: TopNav + Sidebar + Map + BottomPanel
│   │       │   ├── TopNav.tsx          ← Replay timestamp, step counter, mode badge
│   │       │   ├── LeftSidebar.tsx     ← Hospital list sorted by pressure, expand for forecasts
│   │       │   ├── HKMapPanel.tsx      ← Leaflet map, pressure heatmap, hospital markers,
│   │       │   │                          hospital card popup with +1h/+3h forecasts
│   │       │   └── BottomPanel.tsx     ← System-level pressure summary bar
│   │       ├── hooks/
│   │       │   └── useForecast.ts      ← Polls /forecast every 30 s, detects updates,
│   │       │                              triggers "new prediction" flash
│   │       └── data/
│   │           ├── hospitalLocations.ts ← Lat/lng for all 18 HA A&E hospitals
│   │           └── hkData.ts            ← Ambulance + incident stubs (Layer 2, not rendered)
│   ├── .env.example              ← Copy to .env.local before running
│   └── package.json
│
├── scripts/
│   ├── predict_live.py                  ← Live HA feed inference pipeline (imported by backend)
│   ├── replay_history.py                ← Standalone CLI replay (alternative to backend replay)
│   ├── train_forecast_models.py         ← GRU/LSTM/BiLSTM training + feature pipeline
│   ├── train_boosted_tree_models.py     ← BT delta regressor training
│   ├── train_boosted_tree_recall_models.py ← BT directional model training
│   ├── fetch_ae_live.py                 ← Fetch + normalise live HA A&E JSON
│   └── fetch_ae_history.py              ← Download DATA.GOV.HK historical archive
│
├── data/
│   ├── raw/
│   │   └── ae_history_detailed.csv      ← 400k rows, 18 hospitals (committed to repo)
│   └── processed/
│       ├── model_registry/
│       │   ├── gru_delta_v1/            ← GRU delta regressor (1h + 3h)   ← used in demo
│       │   ├── boosted_tree_delta_v1/   ← BT delta regressor (1h + 3h)    ← used in demo
│       │   ├── gru_dir_v1/              ← GRU direction classifier         ← trained, not wired in
│       │   └── boosted_tree_dir_v1/     ← BT direction classifier          ← trained, not wired in
│       └── ae_forecast_outputs/
│           └── seasonal_baselines.json  ← Hour-of-week baseline priors for GRU features
│
├── run.sh             ← Start backend + frontend (Mac/Linux)
├── README.md          ← Setup and run instructions
├── HONESTY.md         ← Disclosure: what is real, mocked, pre-existing
└── STRUCTURE.md       ← This file
```

---

## Key data flow

### On backend startup
1. `main.py` loads `ae_history_detailed.csv` → groups 22,265 timestamps into a dict for O(1) lookups
2. A background thread loads the GRU and BT model checkpoints
3. Once models are ready, `_step_idx` jumps to step 24 (past the GRU lookback warmup)
4. First inference runs immediately for both +1h and +3h
5. Replay thread starts: advances one step every `REPLAY_INTERVAL` seconds (default 20 s)

### Per replay step
```
Replay thread wakes
  → update current values from CSV (always, every step)
  → if step % 2 == 0: submit 1h GRU inference job
  → if step % 4 == 0: submit 3h GRU inference job
  → rebuild payload (current values + cached ML forecasts)
  → store as _payload

ML executor thread (when job arrives):
  → _run_inference_for_snapshot(df, current_ts, horizon_models, ...)
  → GRU vs BT: pick lower validation-std model per hospital
  → update _ml_forecasts cache
  → rebuild payload with current step + new forecasts
```

### Frontend
```
useForecast hook (every 30 s)
  → GET /forecast?_t=<timestamp>    (cache-busting)
  → compare generated_at_utc with previous
  → if changed: setData(d) → re-render all components
```

---

## Model registry format

Each model directory follows this layout:
```
model_registry/<name>/<horizon>/
    models/
        gru.pt                    ← PyTorch checkpoint (GRU)
        hist_gradient_boosting.pkl ← scikit-learn checkpoint (BT)
    ...
```

Checkpoint keys (GRU `.pt`): `model_state_dict`, `feature_cols`, `hospital_to_id`, `lookback`, `hidden_size`, `val_residual_std`, `target_mode` (`delta` or `absolute`), `feature_scaler_mean/scale`.

---

## What is NOT in the repo

| Item | Reason |
|---|---|
| `backend/.venv/` | gitignored — run `pip install -r requirements.txt` |
| `frontend/node_modules/` | gitignored — run `npm install` |
| `frontend/.env.local` | gitignored — copy from `.env.example` |
| `data/processed/predictions/` | gitignored — generated at runtime |
