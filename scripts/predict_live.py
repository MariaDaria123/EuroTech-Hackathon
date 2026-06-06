#!/usr/bin/env python3
"""
FlowGuard real-time A&E pressure inference (Layer 1, serving).

Pulls the live Hong Kong HA A&E feed plus a short tail of recent archived
snapshots, rebuilds the EXACT same feature pipeline used in training, and runs
the trained forecasters to produce a PER-HOSPITAL pressure forecast for each
horizon (+15m / +1h / +3h ...).

Output is written as frontend-ready JSON (data/processed/predictions/latest.json
plus a timestamped copy) and a flat CSV. Each hospital gets, per horizon:
predicted wait minutes, predicted pressure state, a 95% confidence interval, a
confidence label, and the change vs the current value.

This is honest inference: the wait-time data is real; the forecast is a model
prediction with an empirical confidence interval from validation residuals.

Examples:
    python scripts/predict_live.py
    python scripts/predict_live.py --horizons 4 12 --scope per_hospital
    python scripts/predict_live.py --loop --interval 900
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd
import requests
import torch

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

# Reuse the exact training-time feature pipeline + model definition.
from train_forecast_models import (  # noqa: E402
    prepare_from_frame,
    build_feature_cols,
    pressure_state,
    SequenceRegressor,
    STATE_LABELS,
    GRID_FREQ,
    horizon_label,
    safe_name,
)
from fetch_ae_history import (  # noqa: E402
    list_versions_chunked,
    download_snapshot,
    flatten_snapshot,
    today_yyyymmdd,
)
from fetch_ae_live import fetch_snapshot as fetch_live_snapshot  # noqa: E402

DEFAULT_MODELS_DIR = "data/processed/ae_forecast_outputs"
DEFAULT_OUT_DIR = "data/processed/predictions"
DEFAULT_HORIZONS = [4, 12]  # +1h, +3h -- the operationally useful horizons
RAW_COLS = [
    "source_update_time", "hospital",
    "t1wt_minutes", "t2wt_minutes",
    "t3p50_minutes", "t3p95_minutes",
    "t45p50_minutes", "t45p95_minutes",
    "manage_t1_case", "manage_t2_case",
]


def confidence_label(residual_std: float) -> str:
    if residual_std < 8:
        return "high"
    if residual_std < 16:
        return "medium"
    return "low"


def fetch_recent_archive(n_snapshots: int, timeout: int, workers: int) -> List[dict]:
    """Download the last `n_snapshots` archived snapshots to seed the lookback
    window with real, contiguous history."""
    session = requests.Session()
    session.headers.update({"User-Agent": "flowguard-realtime/1.0"})
    end = today_yyyymmdd()
    # Look back a couple of days to be safe around midnight / gaps.
    start_dt = datetime.now() - pd.Timedelta(days=2)
    start = start_dt.strftime("%Y%m%d")
    versions = list_versions_chunked(session, start, end, timeout)
    if not versions:
        return []
    versions = versions[-n_snapshots:]

    rows: List[dict] = []

    def _one(v: str):
        try:
            return flatten_snapshot(download_snapshot(session, v, timeout), v)
        except Exception as e:  # noqa: BLE001
            print(f"  archive {v} failed: {e}", file=sys.stderr)
            return []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for r in pool.map(_one, versions):
            rows.extend(r)
    return rows


def build_recent_frame(target: str, n_snapshots: int, timeout: int, workers: int, live_csv: str | None = None):
    """Combine recent archive tail + accumulated live buffer (optional) + the
    current live snapshot into one raw frame."""
    archive_rows = fetch_recent_archive(n_snapshots, timeout, workers)
    live_rows = fetch_live_snapshot(timeout=timeout)
    live_update = live_rows[0].get("source_update_time") if live_rows else None

    buffer_rows: List[dict] = []
    if live_csv and Path(live_csv).exists():
        buf = pd.read_csv(live_csv)
        buffer_rows = buf.to_dict("records")
        print(f"  loaded {len(buffer_rows)} rows from live buffer {live_csv}", file=sys.stderr)

    combined = [{k: r.get(k) for k in RAW_COLS} for r in (archive_rows + buffer_rows + live_rows)]
    raw = pd.DataFrame(combined, columns=RAW_COLS)
    raw = raw.dropna(subset=["source_update_time", "hospital"])
    # Dedup identical (time, hospital), preferring the live snapshot (later in list).
    raw = raw.drop_duplicates(subset=["source_update_time", "hospital"], keep="last")
    if raw.empty:
        raise RuntimeError("No usable A&E rows fetched (archive + live both empty).")

    prepared, _, _ = prepare_from_frame(raw, target)
    return prepared, live_update, len(archive_rows), len(live_rows)


def apply_seasonal_baselines(df: pd.DataFrame, baselines: dict) -> pd.DataFrame:
    """Overwrite the noisy short-window seasonal columns with the smooth priors
    learned over the full training set (keyed by hospital/hour and hospital/dow/hour)."""
    if not baselines:
        return df
    df = df.copy()
    hour_b = baselines.get("hour_baseline", {})
    hd_b = baselines.get("hour_dow_baseline", {})
    hosp_mean = baselines.get("hospital_mean", {})
    gmean = baselines.get("global_mean", float(df.get("same_hour_baseline", pd.Series([0])).mean()))

    def hour_val(row):
        return hour_b.get(f"{row['hospital']}||{int(row['hour_bucket'])}",
                          hosp_mean.get(row["hospital"], gmean))

    def hd_val(row):
        return hd_b.get(f"{row['hospital']}||{int(row['day_of_week'])}||{int(row['hour_bucket'])}",
                        hour_b.get(f"{row['hospital']}||{int(row['hour_bucket'])}",
                                   hosp_mean.get(row["hospital"], gmean)))

    df["same_hour_baseline"] = df.apply(hour_val, axis=1)
    df["same_hour_dow_baseline"] = df.apply(hd_val, axis=1)
    return df


def load_checkpoint(path: Path, device) -> tuple:
    ck = torch.load(path, map_location=device, weights_only=False)
    model = SequenceRegressor(ck["n_cont_features"], ck["n_hospitals"], ck["model_type"],
                              hidden_size=ck["hidden_size"]).to(device)
    model.load_state_dict(ck["model_state_dict"])
    model.eval()
    return model, ck


def discover_models(models_dir: Path, label: str, scope: str, global_model: str | None):
    """Return (mode, payload) for a horizon.
    mode='per_hospital' -> {hospital_name: ckpt_path}
    mode='global'       -> ckpt_path
    """
    ph_dir = models_dir / label / "models" / "per_hospital"
    if scope in ("auto", "per_hospital") and ph_dir.is_dir() and any(ph_dir.glob("*.pt")):
        return "per_hospital", {p.stem: p for p in ph_dir.glob("*.pt")}

    if scope == "per_hospital":
        raise FileNotFoundError(f"No per-hospital models in {ph_dir}")

    gdir = models_dir / label / "models"
    # Pick requested global arch, else best by recorded test MAE, else any.
    candidates = sorted(gdir.glob("*.pt"))
    if not candidates:
        raise FileNotFoundError(f"No models found in {gdir}")
    if global_model:
        want = gdir / f"{global_model}.pt"
        if want.exists():
            return "global", want
    metrics_csv = models_dir / label / "model_metrics.csv"
    if metrics_csv.exists():
        m = pd.read_csv(metrics_csv).sort_values("mae_minutes")
        best = gdir / f"{m.iloc[0]['model']}.pt"
        if best.exists():
            return "global", best
    return "global", candidates[0]


def predict_window(model, ck, window_df: pd.DataFrame, hosp_idx: int, device) -> float:
    feats = window_df[ck["feature_cols"]].to_numpy(dtype=np.float32)
    mean = np.asarray(ck["feature_scaler_mean"], dtype=np.float32)
    scale = np.asarray(ck["feature_scaler_scale"], dtype=np.float32)
    Xs = (feats - mean) / scale
    xt = torch.tensor(Xs[None, ...], dtype=torch.float32, device=device)
    ht = torch.tensor([hosp_idx], dtype=torch.long, device=device)
    with torch.no_grad():
        ps = float(model(xt, ht).cpu().numpy()[0])
    return ps * ck["target_scaler_scale"] + ck["target_scaler_mean"]


def add_window_seasonal_delta(window: pd.DataFrame, hospital: str, target: str,
                              horizon_steps: int, baselines: dict) -> pd.DataFrame:
    """Compute the horizon-specific diurnal expected-change features on a window,
    using the persisted training seasonal baselines (so values match training)."""
    window = window.copy()
    hd = (baselines or {}).get("hour_dow_baseline", {})
    hosp_mean = (baselines or {}).get("hospital_mean", {})
    gmean = (baselines or {}).get("global_mean", float(window[target].mean()))

    def lookup(dow, hour):
        return hd.get(f"{hospital}||{int(dow)}||{int(hour)}", hosp_mean.get(hospital, gmean))

    tgt = window["timestamp"] + pd.Timedelta(minutes=15 * horizon_steps)
    now_b = np.array([lookup(d, h) for d, h in zip(window["day_of_week"], window["hour_bucket"])])
    tgt_b = np.array([lookup(d, h) for d, h in zip(tgt.dt.dayofweek, tgt.dt.hour)])
    window["target_seasonal_baseline"] = tgt_b
    window["seasonal_expected_change"] = tgt_b - now_b
    return window


def latest_window(g: pd.DataFrame, lookback: int, feature_cols: list) -> pd.DataFrame | None:
    """Most recent CONTIGUOUS, finite, valid window of length `lookback`.

    The public archive lags the live feed by ~a day, so the single live snapshot
    can sit far after the last archived point. Naively taking the last N valid
    rows then spans that gap and yields NaN lags/rolling features. We instead walk
    back from the newest row while each step is valid, 15 min apart, and has all
    features finite -- so we forecast from real contiguous history."""
    g = g.sort_values("timestamp").reset_index(drop=True)
    ts = g["timestamp"].to_numpy()
    valid = g["valid"].to_numpy(dtype=bool)
    finite = np.isfinite(g[feature_cols].to_numpy(dtype=np.float64)).all(axis=1)
    ok = valid & finite
    step = pd.Timedelta(GRID_FREQ)
    for end in range(len(g) - 1, lookback - 2, -1):
        start = end - lookback + 1
        if not ok[start:end + 1].all():
            continue
        gaps = pd.to_datetime(ts[start:end + 1])
        if all((gaps[i] - gaps[i - 1]) == step for i in range(1, len(gaps))):
            return g.iloc[start:end + 1]
    return None


def run_once(args, device) -> dict:
    models_dir = Path(args.models_dir)
    target = args.target

    # Load model sets per horizon (and learn lookback from the checkpoints).
    horizon_models: Dict[str, dict] = {}
    lookback = None
    for h in args.horizons:
        label = horizon_label(h)
        mode, payload = discover_models(models_dir, label, args.scope, args.global_model)
        if mode == "per_hospital":
            sample = load_checkpoint(next(iter(payload.values())), device)[1]
        else:
            sample = load_checkpoint(payload, device)[1]
        lookback = sample["lookback"]
        horizon_models[label] = {"mode": mode, "payload": payload, "horizon_steps": h}
    if lookback is None:
        raise RuntimeError("No models loaded.")

    need = lookback + 16  # window + headroom for 3h rolling / lags
    n_fetch = max(args.snapshots, need)
    prepared, live_update, n_arch, n_live = build_recent_frame(target, n_fetch, args.timeout, args.workers, args.live_csv)
    print(f"Fetched {n_arch} archive rows + {n_live} live rows; live update={live_update}", file=sys.stderr)

    baselines_path = models_dir / "seasonal_baselines.json"
    baselines = None
    if baselines_path.exists():
        baselines = json.loads(baselines_path.read_text(encoding="utf-8"))
        prepared = apply_seasonal_baselines(prepared, baselines)
    else:
        print("  Warning: no seasonal_baselines.json; using window-computed baselines.", file=sys.stderr)

    # Cache loaded models so we don't reload per hospital.
    cache: Dict[Path, tuple] = {}

    def get_model(path: Path):
        if path not in cache:
            cache[path] = load_checkpoint(path, device)
        return cache[path]

    feat_cols = build_feature_cols(prepared, target)
    live_ts = pd.to_datetime(live_update, errors="coerce", dayfirst=True)

    hospitals = sorted(prepared["hospital"].unique())
    out_hospitals = []
    flat_rows = []

    for hospital in hospitals:
        g = prepared[prepared["hospital"] == hospital]
        window = latest_window(g, lookback, feat_cols)
        if window is None:
            print(f"  {hospital}: insufficient recent data, skipping.", file=sys.stderr)
            continue

        last_row = window.iloc[-1]
        anchor_ts = pd.Timestamp(last_row["timestamp"])
        current_val = float(last_row[target])
        current_state = STATE_LABELS[int(pressure_state(np.array([current_val]))[0])]
        as_of = anchor_ts.isoformat()
        anchor_lag_min = None
        if pd.notna(live_ts):
            anchor_lag_min = int(round((live_ts - anchor_ts).total_seconds() / 60))

        forecasts = {}
        model_name = None
        for label, info in horizon_models.items():
            mode, payload = info["mode"], info["payload"]
            if mode == "per_hospital":
                path = payload.get(safe_name(hospital))
                if path is None:
                    continue
                model, ck = get_model(path)
                hosp_idx = 0
                model_name = f"per_hospital_{ck['model_type']}"
            else:
                path = payload
                model, ck = get_model(path)
                hosp_idx = int(ck["hospital_to_id"].get(hospital, 0))
                model_name = f"global_{ck['model_type']}"

            # Horizon-specific diurnal feature, only if the model expects it.
            win = window
            if "seasonal_expected_change" in ck["feature_cols"]:
                win = add_window_seasonal_delta(window, hospital, target, info["horizon_steps"], baselines)
            pred = predict_window(model, ck, win, hosp_idx, device)
            pred = max(0.0, float(pred))
            std = float(ck.get("val_residual_std", 0.0))
            lo = max(0.0, pred - 1.96 * std)
            hi = pred + 1.96 * std
            state_idx = int(pressure_state(np.array([pred]))[0])
            forecasts[label] = {
                "horizon_minutes": info["horizon_steps"] * 15,
                "predicted_minutes": round(pred, 1),
                "predicted_state": STATE_LABELS[state_idx],
                "delta_vs_now_minutes": round(pred - current_val, 1),
                "trend": "rising" if pred > current_val + 2 else ("falling" if pred < current_val - 2 else "stable"),
                "ci95_lower_minutes": round(lo, 1),
                "ci95_upper_minutes": round(hi, 1),
                "confidence": confidence_label(std),
            }
            flat_rows.append({
                "hospital": hospital, "horizon": label,
                "current_minutes": round(current_val, 1), "current_state": current_state,
                "predicted_minutes": round(pred, 1), "predicted_state": STATE_LABELS[state_idx],
                "ci95_lower": round(lo, 1), "ci95_upper": round(hi, 1),
                "confidence": confidence_label(std), "model": model_name,
            })

        out_hospitals.append({
            "hospital": hospital,
            "current": {"minutes": round(current_val, 1), "state": current_state,
                        "as_of": as_of, "anchor_lag_minutes": anchor_lag_min},
            "forecasts": forecasts,
            "model": model_name,
        })

    # System-level roll-up (mean current + mean forecast per horizon).
    system = {"hospitals_count": len(out_hospitals),
              "mean_current_minutes": round(float(np.mean([h["current"]["minutes"] for h in out_hospitals])), 1) if out_hospitals else None}
    for label in horizon_models:
        vals = [h["forecasts"][label]["predicted_minutes"] for h in out_hospitals if label in h["forecasts"]]
        if vals:
            system[f"mean_forecast_{label}_minutes"] = round(float(np.mean(vals)), 1)

    lags = [h["current"]["anchor_lag_minutes"] for h in out_hospitals if h["current"]["anchor_lag_minutes"] is not None]
    median_lag = int(np.median(lags)) if lags else None
    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_update_time": live_update,
        "target": target,
        "target_description": "t3p95_minutes: 95th-percentile wait for semi-urgent (triage cat 3) A&E cases, used as an ED pressure proxy.",
        "horizons": [horizon_label(h) for h in args.horizons],
        "state_labels": STATE_LABELS,
        "data_note": "A&E wait-time data is real (HK Hospital Authority). Forecasts are model predictions with empirical 95% intervals from validation residuals.",
        "freshness": {
            "anchor": "Each forecast is anchored on the most recent contiguous window per hospital (see current.as_of).",
            "median_anchor_lag_minutes": median_lag,
            "note": ("The public archive lags the live feed by ~a day, so a cold start anchors on the last "
                     "archived contiguous window. Run fetch_ae_live.py --loop to accumulate live "
                     "history and pass --live-csv for forecasts anchored at the true current minute."),
        },
        "system": system,
        "hospitals": out_hospitals,
    }
    return payload, flat_rows


def write_outputs(payload: dict, flat_rows: List[dict], out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    latest = out_dir / "latest.json"
    latest.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    stamp = payload["generated_at_utc"].replace(":", "").replace("-", "")
    (out_dir / f"prediction_{stamp}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if flat_rows:
        flat_csv = out_dir / "latest_predictions.csv"
        with flat_csv.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(flat_rows[0].keys()))
            writer.writeheader()
            writer.writerows(flat_rows)
    print(f"Wrote {latest} ({len(payload['hospitals'])} hospitals, horizons {payload['horizons']})", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="FlowGuard real-time per-hospital A&E pressure inference.")
    parser.add_argument("--models-dir", default=DEFAULT_MODELS_DIR)
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    parser.add_argument("--target", default="t3p95_minutes")
    parser.add_argument("--horizons", type=int, nargs="+", default=DEFAULT_HORIZONS,
                        help="Horizons in 15-min steps to serve (must have trained models).")
    parser.add_argument("--scope", choices=["auto", "per_hospital", "global"], default="auto",
                        help="Which models to use. auto=per-hospital if available else global.")
    parser.add_argument("--global-model", default=None, choices=["lstm", "gru", "bilstm"],
                        help="Force a specific global architecture (scope=global/auto fallback).")
    parser.add_argument("--snapshots", type=int, default=48, help="Recent archive snapshots to seed the window.")
    parser.add_argument("--live-csv", default=None, help="Optional accumulated live buffer CSV (from fetch_ae_live.py --loop) for true current-minute anchoring.")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--loop", action="store_true", help="Keep serving on an interval.")
    parser.add_argument("--interval", type=int, default=900, help="Loop interval seconds (default 900=15m).")
    args = parser.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    out_dir = Path(args.out_dir)

    while True:
        try:
            payload, flat_rows = run_once(args, device)
            write_outputs(payload, flat_rows, out_dir)
        except Exception as e:  # noqa: BLE001
            print(f"Inference failed: {e}", file=sys.stderr)
            if not args.loop:
                return 1
        if not args.loop:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
