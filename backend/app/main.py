"""
FlowGuard backend — historical CSV replay + staggered ML forecasts.

Current values come directly from ae_history_detailed.csv (always fresh).
ML model forecasts run in a background thread on a staggered schedule:
  +1h  (GRU delta, best-of-two vs BT): recomputed every 2 replay steps
  +3h  (GRU delta, best-of-two vs BT): recomputed every 3 replay steps

Between ML runs the previous forecast is served (it's stable enough).
If models are not found the backend falls back to CSV look-ahead silently.

Environment:
    REPLAY_INTERVAL   seconds per 15-min historical step  (default 20)
"""
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import torch
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .routing_service import run_routing_simulation

# ─── Paths ────────────────────────────────────────────────────────────────────
REPO_ROOT    = Path(__file__).resolve().parents[2]
SCRIPTS_DIR  = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))   # makes replay_history / predict_live importable

HISTORY_CSV    = Path(os.environ.get("HISTORY_CSV",
                      str(REPO_ROOT / "data/raw/ae_history_detailed.csv")))
MODELS_DIR     = REPO_ROOT / "data/processed/model_registry/gru_delta_v1"
COMPARE_DIR    = REPO_ROOT / "data/processed/model_registry/boosted_tree_delta_v1"
BASELINES_FILE = REPO_ROOT / "data/processed/ae_forecast_outputs/seasonal_baselines.json"
TARGET         = "t3p95_minutes"
REPLAY_INTERVAL = int(os.environ.get("REPLAY_INTERVAL", "20"))
ROUTING_DATA_DIR = Path(__file__).resolve().parent / "data" / "routing"
ROUTING_HOSPITALS_FILE = ROUTING_DATA_DIR / "hospital_coordinates.json"
ROUTING_SCENARIO_FILE = ROUTING_DATA_DIR / "latest_scenario.json"
ROUTING_ASSIGNMENTS_FILE = ROUTING_DATA_DIR / "latest_assignments.json"
ROUTING_COORDINATES_FILE = ROUTING_DATA_DIR / "latest_coordinates_bundle.json"

RAW_COLS = [
    "source_update_time", "hospital",
    "t1wt_minutes", "t2wt_minutes",
    "t3p50_minutes", "t3p95_minutes",
    "t45p50_minutes", "t45p95_minutes",
    "manage_t1_case", "manage_t2_case",
]
CI_Z = 1.28  # 80 % CI

# ─── Import ML pipeline (graceful fallback if missing) ────────────────────────
try:
    from replay_history import _run_inference_for_snapshot
    from predict_live import _load_horizon_info
    from train_forecast_models import horizon_label
    _ML_AVAILABLE = True
except Exception as _e:
    print(f"[FlowGuard] ML pipeline not importable ({_e}) — CSV look-ahead only", flush=True)
    _ML_AVAILABLE = False

# ─── Pressure helpers ─────────────────────────────────────────────────────────
def _pstate(v: float) -> str:
    if v < 30:  return "low"
    if v < 60:  return "moderate"
    if v < 120: return "high"
    return "critical"

def _fmt(ts) -> str:
    return f"{ts.day}/{ts.month}/{ts.year} {ts.hour:02d}:{ts.minute:02d}"

# ─── CSV replay state ─────────────────────────────────────────────────────────
_lock       = threading.Lock()
_grouped:    dict = {}   # {ts → {hospital → t3p95_minutes}}  fast current lookups
_snap_labels: dict = {}  # {ts → "source_update_time" string}
_timestamps: list = []
_df_full:    Optional[pd.DataFrame] = None   # all RAW_COLS — used by ML pipeline
_step_idx:   int  = 0
_payload:    Optional[dict] = None

# ─── ML forecast state ────────────────────────────────────────────────────────
_ml_lock           = threading.Lock()
_ml_forecasts:     dict = {}   # {hospital → {"1h": forecast_dict, "3h": forecast_dict}}
_ml_horizon_models: dict = {}  # label → model info
_ml_horizon_compare: dict = {} # label → compare model info
_ml_baselines      = None
_ml_lookback:      Optional[int] = None
_ml_feat_cols:     set = set()
_ml_model_cache:   dict = {}
_ml_device         = torch.device("cuda" if torch.cuda.is_available() else "cpu")
_ml_executor       = ThreadPoolExecutor(max_workers=1)
_ml_ready          = False   # True once models are loaded

def _load_json_file(path: Path, missing_detail: str) -> dict:
    if not path.exists():
        raise HTTPException(status_code=503, detail=missing_detail)
    return json.loads(path.read_text(encoding="utf-8"))


class RoutingSimulationRequest(BaseModel):
    ambulances: int = Field(default=20, ge=1, le=200)
    patients: int = Field(default=10, ge=1, le=100)
    seed: int | None = None
    speed_kmh: float = Field(default=35.0, gt=0.0, le=120.0)
    max_severity_5_hospital_travel_minutes: float = Field(default=20.0, gt=1.0, le=120.0)


# ─── Payload builder ──────────────────────────────────────────────────────────
def _build_payload(step: int) -> dict:
    ts   = _timestamps[step]
    cur  = _grouped.get(ts, {})
    total = len(_timestamps)

    with _ml_lock:
        ml_snap = {h: dict(fc) for h, fc in _ml_forecasts.items()}

    hospitals_out = []
    for hospital in sorted(cur.keys()):
        cur_val = cur[hospital]
        ml_h    = ml_snap.get(hospital, {})
        forecasts: dict = {}

        for label, ahead in [("1h", 4), ("3h", 12)]:
            fi = step + ahead
            # Predicted timestamp for this horizon
            pred_ts   = _timestamps[fi] if fi < len(_timestamps) else None
            pred_hour = f"{pred_ts.hour:02d}:{pred_ts.minute:02d}" if pred_ts else None
            pred_time = _fmt(pred_ts) if pred_ts else None

            if label in ml_h:
                entry = dict(ml_h[label])
                entry["predicted_at_hour"] = pred_hour
                entry["predicted_at_time"] = pred_time
                forecasts[label] = entry
            elif pred_ts is not None:
                # CSV look-ahead fallback until first ML run completes
                fv    = _grouped.get(pred_ts, {}).get(hospital, cur_val)
                delta = round(fv - cur_val, 1)
                forecasts[label] = {
                    "horizon_minutes":      ahead * 15,
                    "predicted_minutes":    round(fv, 1),
                    "predicted_state":      _pstate(fv),
                    "delta_vs_now_minutes": delta,
                    "trend":  "rising" if delta > 2 else ("falling" if delta < -2 else "stable"),
                    "ci80_lower_minutes":   round(fv, 1),
                    "ci80_upper_minutes":   round(fv, 1),
                    "confidence":           "high",
                    "model_chosen":         "historical-look-ahead",
                    "model_chosen_std":     0.0,
                    "predicted_at_hour":    pred_hour,
                    "predicted_at_time":    pred_time,
                }

        hospitals_out.append({
            "hospital": hospital,
            "current":  {"minutes": round(cur_val, 1), "state": _pstate(cur_val),
                         "as_of": ts.isoformat(), "anchor_lag_minutes": 0},
            "forecasts": forecasts,
            "model": ml_h.get("1h", {}).get("model_chosen", "historical-look-ahead"),
        })

    snap_str = _snap_labels.get(ts, _fmt(ts))
    using_ml = bool(ml_snap)
    return {
        "generated_at_utc":      datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_update_time":    snap_str,
        "replay_simulated_time": _fmt(ts),
        "replay_step_index":     step + 1,
        "replay_total_steps":    total,
        "target":                TARGET,
        "target_description":    "95th-percentile wait for semi-urgent (triage cat 3) cases.",
        "horizons":              ["1h", "3h"],
        "state_labels":          {"low": "low", "moderate": "moderate",
                                  "high": "high", "critical": "critical"},
        "is_live":               False,
        "live_source":           "historical-replay",
        "context_seed":          "historical-csv",
        "data_note": (
            f"Historical replay — step {step + 1}/{total}. "
            + ("GRU model forecasts (+1h every 2 steps, +3h every 3 steps)."
               if using_ml else
               "CSV look-ahead (ML models loading…).")
        ),
        "summary": {"hospitals_processed": len(hospitals_out),
                    "hospitals_predicted":  len(hospitals_out),
                    "hospitals_skipped":    0},
        "system":  {"hospitals_count": len(hospitals_out),
                    "mean_current_minutes": round(
                        sum(h["current"]["minutes"] for h in hospitals_out)
                        / max(len(hospitals_out), 1), 1)},
        "hospitals": hospitals_out,
    }


# ─── ML inference job (runs in executor thread) ───────────────────────────────
def _run_ml_for_step(step: int, horizon_labels: list[str]):
    """Run inference for the given horizons at `step` and update the cache."""
    global _payload
    if _df_full is None or not _ml_ready:
        return

    current_ts = _timestamps[step]
    snap_str   = _snap_labels.get(current_ts, _fmt(current_ts))

    h_models  = {k: v for k, v in _ml_horizon_models.items() if k in horizon_labels}
    h_compare = {k: v for k, v in _ml_horizon_compare.items() if k in horizon_labels}
    if not h_models:
        return

    try:
        out_hospitals, _ = _run_inference_for_snapshot(
            df_history       = _df_full,
            current_ts       = current_ts,
            snap_str         = snap_str,
            horizon_models   = h_models,
            horizon_compare  = h_compare,
            baselines        = _ml_baselines,
            lookback         = _ml_lookback,
            required_feat_cols = _ml_feat_cols,
            target           = TARGET,
            cache            = _ml_model_cache,
            device           = _ml_device,
        )
    except Exception as e:
        print(f"[FlowGuard] ML inference error at step {step}: {e}", flush=True)
        return

    if not out_hospitals:
        return

    with _ml_lock:
        for h in out_hospitals:
            hosp = h["hospital"]
            if hosp not in _ml_forecasts:
                _ml_forecasts[hosp] = {}
            for lbl, fdata in h["forecasts"].items():
                _ml_forecasts[hosp][lbl] = fdata

    # Rebuild with current step (not inference step — inference may have taken >1 interval)
    with _lock:
        _payload = _build_payload(_step_idx)

    labels_str = "+".join(horizon_labels)
    print(f"[FlowGuard] ML {labels_str} updated @ step {step + 1}", flush=True)


# ─── Background replay thread ─────────────────────────────────────────────────
def _replay_loop():
    global _step_idx, _payload
    while True:
        time.sleep(REPLAY_INTERVAL)
        with _lock:
            if not _timestamps:
                continue
            _step_idx = (_step_idx + 1) % len(_timestamps)
            step = _step_idx

        # Schedule ML inference on staggered cadence
        if _ml_ready:
            to_run = []
            if step % 2 == 0:
                to_run.append("1h")
            if step % 4 == 0:
                to_run.append("3h")
            if to_run:
                _ml_executor.submit(_run_ml_for_step, step, to_run)

        # Immediately serve current values + cached ML forecasts
        with _lock:
            _payload = _build_payload(step)


# ─── Startup: load CSV then load models ───────────────────────────────────────
def _load_csv():
    global _grouped, _snap_labels, _timestamps, _df_full, _step_idx, _payload

    if not HISTORY_CSV.exists():
        print(f"[FlowGuard] CSV not found: {HISTORY_CSV}", flush=True)
        return

    needed = set(RAW_COLS)
    df = pd.read_csv(HISTORY_CSV, usecols=lambda c: c in needed)
    df["ts"] = pd.to_datetime(df["source_update_time"], dayfirst=True, errors="coerce")
    df = df.dropna(subset=["ts", "hospital"]).sort_values("ts")
    df[TARGET] = pd.to_numeric(df[TARGET], errors="coerce").fillna(0)

    grouped:     dict = {}
    snap_labels: dict = {}
    for ts, grp in df.groupby("ts", sort=True):
        grouped[ts]     = {str(r["hospital"]): float(r[TARGET]) for _, r in grp.iterrows()}
        snap_labels[ts] = str(grp.iloc[0]["source_update_time"])

    timestamps = sorted(grouped.keys())
    print(f"[FlowGuard] CSV loaded — {len(df)} rows, {len(timestamps)} snapshots  "
          f"({timestamps[0]} → {timestamps[-1]})", flush=True)

    with _lock:
        _grouped     = grouped
        _snap_labels = snap_labels
        _timestamps  = timestamps
        _df_full     = df
        _step_idx    = 0
        _payload     = _build_payload(0)


def _load_models():
    """Load GRU + BT models for 1h and 3h in a background thread."""
    global _ml_horizon_models, _ml_horizon_compare, _ml_baselines
    global _ml_lookback, _ml_feat_cols, _ml_ready
    global _step_idx, _payload

    if not _ML_AVAILABLE:
        return
    if not MODELS_DIR.exists():
        print(f"[FlowGuard] Models dir not found: {MODELS_DIR}", flush=True)
        return

    try:
        hm, hc = {}, {}
        lookback = None
        feat_cols: set = set()

        for steps in [4, 12]:   # 4 × 15min = 1h,  12 × 15min = 3h
            lbl = horizon_label(steps)
            fam, mod, pay, samp = _load_horizon_info(MODELS_DIR, steps, "auto", None, _ml_device)
            feat_cols.update(samp.get("feature_cols") or samp.get("base_feature_cols", []))
            lookback = samp["lookback"]
            hm[lbl] = {"family": fam, "mode": mod, "payload": pay, "horizon_steps": steps}

            if COMPARE_DIR.exists():
                try:
                    fam2, mod2, pay2, samp2 = _load_horizon_info(COMPARE_DIR, steps, "auto", None, _ml_device)
                    feat_cols.update(samp2.get("feature_cols") or samp2.get("base_feature_cols", []))
                    hc[lbl] = {"family": fam2, "mode": mod2, "payload": pay2, "horizon_steps": steps}
                except FileNotFoundError:
                    pass

        baselines = None
        if BASELINES_FILE.exists():
            baselines = json.loads(BASELINES_FILE.read_text(encoding="utf-8"))

        _ml_horizon_models  = hm
        _ml_horizon_compare = hc
        _ml_baselines       = baselines
        _ml_lookback        = lookback
        _ml_feat_cols       = feat_cols
        _ml_ready           = True

        # Skip past the warmup window so the first step served already has GRU forecasts.
        # need = lookback + 16 (same formula as replay_history.py).
        warmup = (lookback or 8) + 16
        with _lock:
            if _step_idx < warmup and len(_timestamps) > warmup:
                _step_idx = warmup
                _payload  = _build_payload(_step_idx)
                print(f"[FlowGuard] Skipped warmup — starting at step {warmup + 1}", flush=True)
            step = _step_idx

        print(f"[FlowGuard] ML models ready — horizons {list(hm.keys())}, "
              f"lookback {lookback}, warmup {warmup}, compare {'yes' if hc else 'no'}", flush=True)

        # Kick off first inference immediately for both horizons
        _ml_executor.submit(_run_ml_for_step, step, ["1h", "3h"])

    except Exception as e:
        print(f"[FlowGuard] Model loading failed: {e}", flush=True)


# ─── FastAPI app ──────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    _load_csv()
    threading.Thread(target=_load_models, daemon=True).start()
    threading.Thread(target=_replay_loop, daemon=True).start()
    yield

app = FastAPI(title="FlowGuard API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_NO_CACHE = {
    "Cache-Control": "no-cache, no-store, must-revalidate",
    "Pragma": "no-cache",
    "Expires": "0",
}


@app.get("/health")
def health():
    with _lock:
        step  = _step_idx
        total = len(_timestamps)
    return {"status": "ok", "step": step + 1, "total": total,
            "csv_loaded": total > 0, "ml_ready": _ml_ready}


@app.get("/forecast")
def get_forecast():
    with _lock:
        p = _payload
    if p is None:
        raise HTTPException(status_code=503, detail=f"CSV not loaded yet. Expected: {HISTORY_CSV}")
    return JSONResponse(content=p, headers=_NO_CACHE)


@app.get("/forecast/hospitals")
def list_forecast_hospitals():
    with _lock:
        p = _payload
    if p is None:
        raise HTTPException(status_code=503, detail="CSV not loaded yet.")
    return {"generated_at_utc": p.get("generated_at_utc"),
            "source_update_time": p.get("source_update_time"),
            "hospitals": [h["hospital"] for h in p.get("hospitals", [])]}


@app.get("/forecast/{hospital}")
def get_forecast_for_hospital(hospital: str):
    with _lock:
        p = _payload
    if p is None:
        raise HTTPException(status_code=503, detail="CSV not loaded yet.")
    needle = hospital.strip().lower()
    for h in p.get("hospitals", []):
        if h["hospital"].lower() == needle:
            return {"generated_at_utc": p.get("generated_at_utc"),
                    "source_update_time": p.get("source_update_time"),
                    "target": p.get("target"), **h}
    raise HTTPException(status_code=404, detail=f"Hospital not found: {hospital}")


@app.get("/risk")
def get_risk():
    return {"risk_level": "medium", "score": 62, "summary": "Placeholder."}


@app.get("/routing/hospitals")
def get_routing_hospitals():
    """Real hospital coordinates for the routing map layer."""
    return _load_json_file(
        ROUTING_HOSPITALS_FILE,
        "No routing hospital coordinates available yet. Run the routing simulation first.",
    )


@app.get("/routing/scenario")
def get_routing_scenario():
    """Latest simulated ambulances and patient-call coordinates."""
    return _load_json_file(
        ROUTING_SCENARIO_FILE,
        "No routing scenario available yet. Run the routing simulation first.",
    )


@app.get("/routing/assignments")
def get_routing_assignments():
    """Latest simulated routing decisions and assignment metrics."""
    return _load_json_file(
        ROUTING_ASSIGNMENTS_FILE,
        "No routing assignments available yet. Run the routing simulation first.",
    )


@app.get("/routing/coordinates")
def get_routing_coordinates():
    """Frontend-ready routing bundle with hospitals, ambulances, patients, and assignments."""
    return _load_json_file(
        ROUTING_COORDINATES_FILE,
        "No routing coordinate bundle available yet. Run the routing simulation first.",
    )


@app.post("/routing/simulate")
def post_routing_simulation(request: RoutingSimulationRequest):
    """Generate a fresh simulated ambulance-routing scenario and persist it for the frontend."""
    return run_routing_simulation(
        ambulances=request.ambulances,
        patients=request.patients,
        seed=request.seed,
        speed_kmh=request.speed_kmh,
        max_severity_5_hospital_travel_minutes=request.max_severity_5_hospital_travel_minutes,
    )
