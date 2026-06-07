# FlowGuard

**FlowGuard** forecasts emergency department (A&E) pressure across Hong Kong hospitals using real historical wait-time data from the Hospital Authority, then shows how pressure-aware ambulance routing could outperform naive nearest-hospital routing.

Built for the **EuroTech × HKTE Hackathon 2026**.

---

## What it does

1. **Replays 8 months of real HK A&E wait-time data** (Oct 2025 → Jun 2026) one 15-minute snapshot at a time.
2. **Runs trained forecasting models** to estimate ED pressure per hospital at +1h and +3h.
3. **Visualises current pressure + forecasts** on an interactive Hong Kong map with hospital markers, heatmap layers, and per-hospital cards.
4. **Demonstrates simulated ambulance routing** using synthetic ambulances and incidents plus pressure-aware hospital assignment logic.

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

# Optional: install backend deps from repo root instead
# pip install -r requirements.txt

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

The backend loads `data/raw/ae_history_detailed.csv` at startup, skips the model warmup window, then replays one 15-minute historical snapshot every **20 seconds** of real time. A background thread runs the forecast pipeline on a staggered schedule:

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

```text
EuroTech-Hackathon/
├── backend/       # FastAPI backend and routing endpoints
├── frontend/      # Next.js frontend demo
├── data/          # raw, processed, and synthetic data
├── docs/          # project documentation
├── scripts/       # training, evaluation, replay, and simulation scripts
├── shared/        # shared schemas/types
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

Key paths:

```text
backend/app/main.py                    FastAPI replay + forecast API
scripts/train_forecast_models.py       GRU/LSTM training
scripts/train_boosted_tree_*.py        Boosted-tree forecasting variants
scripts/routing_heuristic.py           Synthetic ambulance routing demo
scripts/simulation_generator.py        Synthetic ambulance/incident generation
data/raw/ae_history_detailed.csv       Historical A&E dataset
data/processed/model_registry/         Trained model artifacts used by the demo
```

---

## API endpoints

| Endpoint | Description |
|---|---|
| `GET /health` | Status, current step, total steps, `ml_ready` flag |
| `GET /forecast` | Full per-hospital forecast payload |
| `GET /forecast/hospitals` | Hospital name list |
| `GET /forecast/{hospital}` | Single-hospital forecast |
| `GET /routing/coordinates` | Combined hospital, ambulance, incident, and assignment payload for the routing demo |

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

## Data notes

- `data/raw/ae_history_detailed.csv` is intentionally committed because the demo and training scripts depend on it.
- Several processed forecasting/model output files are intentionally committed because they power the demo without retraining.
- Runtime routing snapshots under `backend/app/data/routing/latest_*.json` are generated automatically and should not stay committed.

---

## Honesty

See [`HONESTY.md`](HONESTY.md). Short version: the wait-time data and trained forecast models are real; the ambulance locations, incidents, and routing simulation are synthetic.
