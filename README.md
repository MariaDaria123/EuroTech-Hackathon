# FlowGuard

**FlowGuard** forecasts emergency department (A&E) pressure across Hong Kong hospitals using real historical wait-time data from the Hospital Authority, then shows how pressure-aware ambulance routing could outperform naive nearest-hospital routing.

Built for the **EuroTech × HKTE Hackathon 2026**.

---

## What it does

1. **Replays 8 months of real HK A&E wait-time data** (Oct 2025 → Jun 2026) one 15-minute snapshot at a time.
2. **Runs a trained GRU model** to forecast ED pressure per hospital at +1h and +3h.
3. **Visualises current pressure + forecasts** on an interactive Hong Kong map with heatmap, hospital markers, and per-hospital cards.

See [`HONESTY.md`](HONESTY.md) for exactly what is real, what is simulated, and what we do not claim.

---

## Requirements

| Tool | Version |
|---|---|
| Python | 3.12 |
| Node.js | LTS (18+) |
| npm | 8+ |

---

## Quick start

```bash
# 1. Clone
git clone <repo-url>
cd EuroTech-Hackathon

# 2. Backend Python environment
cd backend
python3.12 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cd ..

# 3. Frontend dependencies
cd frontend
npm install
cp .env.example .env.local       # sets NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
cd ..

# 4. Run everything
./run.sh
```

Then open **http://localhost:3000**.

### Windows
```bat
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
cd ..\frontend
npm install
copy .env.example .env.local
cd ..
```
Then start the backend and frontend in two separate terminals (see Manual start below).

---

## How it works

`./run.sh` starts two processes:

| Process | Command | URL |
|---|---|---|
| Backend (FastAPI) | `uvicorn app.main:app` | http://127.0.0.1:8000 |
| Frontend (Next.js) | `next dev` | http://localhost:3000 |

The backend loads `data/raw/ae_history_detailed.csv` at startup, skips the model warmup window, then replays one 15-minute historical snapshot every **20 seconds** of real time. A background thread runs the GRU model on a staggered schedule:

- **+1h forecast** — recomputed every 2 replay steps (~40 s real time)
- **+3h forecast** — recomputed every 4 replay steps (~80 s real time)

Between model runs the previous forecast is served from cache. The `/health` endpoint reports `step`, `total`, and `ml_ready`.

### Replay speed

```bash
REPLAY_INTERVAL=10 ./run.sh   # faster (10 s per 15-min step)
REPLAY_INTERVAL=60 ./run.sh   # slower (1 min per step)
```

---

## Manual start

```bash
# Terminal 1 — backend
cd backend
source .venv/bin/activate
REPLAY_INTERVAL=20 uvicorn app.main:app --host 127.0.0.1 --port 8000

# Terminal 2 — frontend
cd frontend
npm run dev
```

---

## Project structure

```
backend/
  app/main.py          FastAPI — CSV replay + GRU inference + /forecast endpoint
  requirements.txt

frontend/
  app/
    figma/
      components/      Dashboard, TopNav, LeftSidebar, HKMapPanel, BottomPanel
      hooks/           useForecast.ts — polls /forecast every 30 s
      data/            hospitalLocations.ts, hkData.ts (Layer 2 stubs)

scripts/
  train_forecast_models.py         GRU/LSTM training
  train_boosted_tree_*.py          BT delta + direction models
  predict_live.py                  Live inference pipeline (imported by backend)
  replay_history.py                Standalone historical replay (CLI alternative)
  fetch_ae_live.py / history.py    HA feed fetchers

data/
  raw/ae_history_detailed.csv      ~400k rows, 18 hospitals, Oct 2025–Jun 2026
  processed/model_registry/        Trained GRU + BT model artifacts (git-tracked)
  processed/ae_forecast_outputs/   Seasonal baselines
```

---

## API endpoints

| Endpoint | Description |
|---|---|
| `GET /health` | Status, current step, total steps, `ml_ready` flag |
| `GET /forecast` | Full per-hospital forecast payload |
| `GET /forecast/hospitals` | Hospital name list |
| `GET /forecast/{hospital}` | Single-hospital forecast |

---

## Models

| Registry | Type | Val residual std (1h / 3h) |
|---|---|---|
| `gru_delta_v1` | GRU sequence regressor | 9.64 / 10.25 |
| `boosted_tree_delta_v1` | Histogram gradient boosting | 9.80 / 10.44 |

The backend picks the lower-std model per hospital per horizon (currently GRU wins for all).

**Target metric:** `t3p95_minutes` — 95th-percentile wait for semi-urgent (triage category 3) cases.

**Pressure states:** `low` < 30 min · `moderate` 30–60 · `high` 60–120 · `critical` > 120.

---

## Honesty

See [`HONESTY.md`](HONESTY.md). Short version: the wait-time data and models are real; the ambulance locations and routing simulation are not.
