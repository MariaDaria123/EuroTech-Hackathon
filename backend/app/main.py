"""
FlowGuard backend — self-contained historical A&E replay.

Loads ae_history_detailed.csv at startup and walks through it one 15-minute
snapshot at a time, advancing every REPLAY_INTERVAL seconds (default: 20).

No internet, no ML models, no latest.json required.
Forecasts (+1h / +3h) are actual future values from the same CSV.

Environment:
    REPLAY_INTERVAL   seconds between steps  (default 20)
    HISTORY_CSV       path to CSV file       (default: data/raw/ae_history_detailed.csv)
"""
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

# ─── Config ───────────────────────────────────────────────────────────────────
REPO_ROOT = Path(__file__).resolve().parents[2]
HISTORY_CSV = Path(os.environ.get("HISTORY_CSV", str(REPO_ROOT / "data" / "raw" / "ae_history_detailed.csv")))
REPLAY_INTERVAL = int(os.environ.get("REPLAY_INTERVAL", "20"))

# Pressure state thresholds — mirrors training pipeline
def _pstate(v: float) -> str:
    if v < 30:  return "low"
    if v < 60:  return "moderate"
    if v < 120: return "high"
    return "critical"

# Cross-platform timestamp display (avoids %-d Linux-specific strftime flag)
def _fmt(ts: "pd.Timestamp") -> str:
    return f"{ts.day}/{ts.month}/{ts.year} {ts.hour:02d}:{ts.minute:02d}"

# ─── Replay state (shared between startup + background thread + /forecast) ───
_lock    = threading.Lock()
_ready   = threading.Event()
_grouped: dict[object, dict[str, float]]  = {}   # ts → {hospital → minutes}
_snap_labels: dict[object, str]           = {}   # ts → "source_update_time" string
_timestamps: list                         = []
_step_idx: int                            = 0
_payload: Optional[dict]                 = None


def _build_payload(step: int) -> dict:
    ts   = _timestamps[step]
    cur  = _grouped.get(ts, {})
    total = len(_timestamps)

    hospitals_out = []
    for hospital in sorted(cur.keys()):
        cur_val = cur[hospital]
        forecasts: dict = {}

        for label, ahead in [("1h", 4), ("3h", 12)]:
            fi = step + ahead
            if fi < len(_timestamps):
                fts = _timestamps[fi]
                fv  = _grouped.get(fts, {}).get(hospital, cur_val)
                delta = round(fv - cur_val, 1)
                forecasts[label] = {
                    "horizon_minutes":      ahead * 15,
                    "predicted_minutes":    round(fv, 1),
                    "predicted_state":      _pstate(fv),
                    "delta_vs_now_minutes": delta,
                    "trend":               "rising" if delta > 2 else ("falling" if delta < -2 else "stable"),
                    # CI = exact value (these are actual historical readings, not ML predictions)
                    "ci80_lower_minutes":  round(fv, 1),
                    "ci80_upper_minutes":  round(fv, 1),
                    "confidence":          "high",
                    "model_chosen":        "historical-look-ahead",
                    "model_chosen_std":    0.0,
                }

        hospitals_out.append({
            "hospital": hospital,
            "current":  {"minutes": round(cur_val, 1), "state": _pstate(cur_val),
                         "as_of": ts.isoformat(), "anchor_lag_minutes": 0},
            "forecasts": forecasts,
            "model":    "historical-look-ahead",
        })

    snap_str = _snap_labels.get(ts, _fmt(ts))
    return {
        "generated_at_utc":      datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_update_time":    snap_str,
        "replay_simulated_time": _fmt(ts),
        "replay_step_index":     step + 1,
        "replay_total_steps":    total,
        "target":                "t3p95_minutes",
        "target_description":    "95th-percentile wait for semi-urgent (triage cat 3) cases.",
        "horizons":              ["1h", "3h"],
        "state_labels":          {"low": "low", "moderate": "moderate", "high": "high", "critical": "critical"},
        "is_live":               False,
        "live_source":           "historical-replay",
        "context_seed":          "historical-csv",
        "data_note": (
            f"Historical replay — step {step + 1}/{total}. "
            "Current values are real HK HA A&E wait times. "
            "Forecasts (+1h/+3h) are actual future values from the same dataset."
        ),
        "summary": {"hospitals_processed": len(hospitals_out),
                    "hospitals_predicted": len(hospitals_out), "hospitals_skipped": 0},
        "system":  {"hospitals_count": len(hospitals_out),
                    "mean_current_minutes": round(
                        sum(h["current"]["minutes"] for h in hospitals_out) / max(len(hospitals_out), 1), 1)},
        "hospitals": hospitals_out,
    }


def _replay_loop():
    global _step_idx, _payload
    while True:
        time.sleep(REPLAY_INTERVAL)
        with _lock:
            if not _timestamps:
                continue
            _step_idx = (_step_idx + 1) % len(_timestamps)
            _payload  = _build_payload(_step_idx)


def _load_csv():
    global _grouped, _snap_labels, _timestamps, _step_idx, _payload

    if not HISTORY_CSV.exists():
        print(f"[FlowGuard] WARNING: CSV not found at {HISTORY_CSV}", flush=True)
        print("[FlowGuard] /forecast will return 503 until the file is present.", flush=True)
        return

    needed = {"source_update_time", "hospital", "t3p95_minutes"}
    df = pd.read_csv(HISTORY_CSV, usecols=lambda c: c in needed)
    df["ts"] = pd.to_datetime(df["source_update_time"], dayfirst=True, errors="coerce")
    df = df.dropna(subset=["ts", "hospital"])
    df["t3p95_minutes"] = pd.to_numeric(df["t3p95_minutes"], errors="coerce").fillna(0)
    df = df.sort_values("ts")

    # Pre-group for O(1) step lookups (avoids scanning 400k rows per step)
    grouped:    dict = {}
    snap_labels: dict = {}
    for ts, grp in df.groupby("ts", sort=True):
        grouped[ts] = {str(r["hospital"]): float(r["t3p95_minutes"]) for _, r in grp.iterrows()}
        snap_labels[ts] = str(grp.iloc[0]["source_update_time"])

    timestamps = sorted(grouped.keys())
    print(f"[FlowGuard] Loaded {len(df)} rows, {len(timestamps)} snapshots  "
          f"({timestamps[0]} → {timestamps[-1]})", flush=True)

    with _lock:
        _grouped     = grouped
        _snap_labels = snap_labels
        _timestamps  = timestamps
        _step_idx    = 0
        _payload     = _build_payload(0)

    _ready.set()
    t = threading.Thread(target=_replay_loop, daemon=True)
    t.start()
    print(f"[FlowGuard] Replay running — {len(timestamps)} steps, {REPLAY_INTERVAL}s per step", flush=True)


# ─── FastAPI app ──────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    _load_csv()
    yield

app = FastAPI(title="FlowGuard API", lifespan=lifespan)

# Allow all origins — Next.js may land on 3001 if 3000 is busy
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_NO_CACHE = {
    "Cache-Control": "no-cache, no-store, must-revalidate",
    "Pragma":        "no-cache",
    "Expires":       "0",
}


@app.get("/health")
def health():
    with _lock:
        step  = _step_idx
        total = len(_timestamps)
    return {"status": "ok", "step": step + 1, "total": total, "csv_loaded": total > 0}


@app.get("/forecast")
def get_forecast():
    """Current replay step — real HK A&E wait times from historical CSV.
    Advances one 15-min historical step every REPLAY_INTERVAL real seconds."""
    with _lock:
        p = _payload
    if p is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "CSV not loaded yet. "
                f"Expected: {HISTORY_CSV}. "
                "Wait a moment and try again, or check the backend logs."
            ),
        )
    return JSONResponse(content=p, headers=_NO_CACHE)


@app.get("/forecast/hospitals")
def list_forecast_hospitals():
    with _lock:
        p = _payload
    if p is None:
        raise HTTPException(status_code=503, detail="CSV not loaded yet.")
    return {
        "generated_at_utc":    p.get("generated_at_utc"),
        "source_update_time":  p.get("source_update_time"),
        "hospitals": [h["hospital"] for h in p.get("hospitals", [])],
    }


@app.get("/forecast/{hospital}")
def get_forecast_for_hospital(hospital: str):
    with _lock:
        p = _payload
    if p is None:
        raise HTTPException(status_code=503, detail="CSV not loaded yet.")
    needle = hospital.strip().lower()
    for h in p.get("hospitals", []):
        if h["hospital"].lower() == needle:
            return {
                "generated_at_utc":   p.get("generated_at_utc"),
                "source_update_time": p.get("source_update_time"),
                "target":             p.get("target"),
                **h,
            }
    raise HTTPException(status_code=404, detail=f"Hospital not found: {hospital}")


@app.get("/risk")
def get_risk():
    """Placeholder — not used in current FlowGuard demo."""
    return {"risk_level": "medium", "score": 62, "summary": "Placeholder."}
