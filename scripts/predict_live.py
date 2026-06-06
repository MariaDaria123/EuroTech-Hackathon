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
    # Live (fetches the HA feed + recent network archive tail):
    python scripts/predict_live.py
    python scripts/predict_live.py --horizons 4 12 --scope per_hospital
    python scripts/predict_live.py --loop --interval 900

    # Fully OFFLINE (no internet) -- seed the lookback from the local history CSV
    # and read the live snapshot from a saved aedwtdata2-en.json:
    python scripts/predict_live.py \\
        --history-csv data/raw/ae_history_detailed.csv \\
        --live-json-file data/raw/sample_live.json \\
        --horizons 1 \\
        --flat-out data/processed/predictions/live_predictions.json
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import pickle
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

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
    build_tree_feature_cols,
    add_wait_delta_features,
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
from fetch_ae_live import (  # noqa: E402
    fetch_snapshot as fetch_live_snapshot,
    load_snapshot_file as load_live_snapshot_file,
    API_URL as DEFAULT_API_URL,
)

DEFAULT_MODELS_DIR = "data/processed/ae_forecast_outputs"
DEFAULT_OUT_DIR = "data/processed/predictions"
DEFAULT_HISTORY_CSV = "data/raw/ae_history_detailed.csv"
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


def load_history_tail(history_csv: str, n_snapshots: int) -> List[dict]:
    """Seed the lookback window from the LOCAL historical CSV instead of the
    network archive. Keeps only the most recent `n_snapshots` distinct snapshots
    so we get a contiguous recent tail without loading the whole file into the
    grid. This is FALLBACK context: it is real historical data, but it lags the
    live feed (see HONESTY.md), so forecasts seeded this way are anchored on the
    last archived contiguous window, not the true current minute."""
    df = pd.read_csv(history_csv, usecols=lambda c: c in set(RAW_COLS))
    if "source_update_time" not in df.columns:
        raise ValueError(f"History CSV {history_csv} missing source_update_time column.")
    # Distinct snapshots in file order; keep the last n_snapshots of them.
    snaps = df["source_update_time"].drop_duplicates()
    keep = set(snaps.tail(n_snapshots))
    tail = df[df["source_update_time"].isin(keep)]
    return [{k: r.get(k) for k in RAW_COLS} for r in tail.to_dict("records")]


def build_recent_frame(target: str, n_snapshots: int, timeout: int, workers: int,
                       live_csv: str | None = None, history_csv: str | None = None,
                       live_json_file: str | None = None, api_url: str = DEFAULT_API_URL):
    """Combine recent history (local CSV tail OR network archive) + accumulated
    live buffer (optional) + the current live snapshot (from API or local file)
    into one raw frame, then run the shared training-time normalization."""
    # Seed context: prefer a local history CSV (offline-friendly) over the network
    # archive fetch when one is provided.
    if history_csv:
        archive_rows = load_history_tail(history_csv, n_snapshots)
        seed_source = f"local history CSV {history_csv}"
    else:
        archive_rows = fetch_recent_archive(n_snapshots, timeout, workers)
        seed_source = "network archive"
    print(f"  seeded lookback context from {seed_source}: {len(archive_rows)} rows", file=sys.stderr)

    # Current live snapshot: from a saved JSON file (offline) or the live API.
    if live_json_file:
        live_rows = load_live_snapshot_file(live_json_file)
        print(f"  loaded live snapshot from file {live_json_file}: {len(live_rows)} rows", file=sys.stderr)
    else:
        live_rows = fetch_live_snapshot(timeout=timeout, api_url=api_url)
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
        raise RuntimeError("No usable A&E rows fetched (seed + live both empty).")

    prepared, _, _ = prepare_from_frame(raw, target)
    # Add the short-horizon wait-delta features so tree_delta / delta models
    # (GRU delta + Boosted Tree Delta) find their inputs. Harmless for plain RNN
    # models, which slice only their own feature_cols.
    prepared = add_wait_delta_features(prepared)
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


def load_tree_checkpoint(path: Path, device=None) -> tuple:
    """Load a Boosted Tree Delta checkpoint (sklearn model + metadata pickle)."""
    with open(path, "rb") as fh:
        ck = pickle.load(fh)
    return ck["model"], ck


def discover_models(models_dir: Path, label: str, scope: str, global_model: str | None):
    """Return (family, mode, payload) for a horizon.
    family='rnn'          -> torch SequenceRegressor checkpoint(s)
    family='boosted_tree' -> sklearn HistGradientBoosting pickle
    mode='per_hospital'   -> {hospital_name: ckpt_path}   (rnn only)
    mode='global'/'global_tabular' -> single model path
    RNN (.pt) takes precedence; falls back to a boosted-tree (.pkl) if present.
    """
    gdir = models_dir / label / "models"
    ph_dir = gdir / "per_hospital"
    if scope in ("auto", "per_hospital") and ph_dir.is_dir() and any(ph_dir.glob("*.pt")):
        return "rnn", "per_hospital", {p.stem: p for p in ph_dir.glob("*.pt")}
    if scope == "per_hospital":
        raise FileNotFoundError(f"No per-hospital models in {ph_dir}")

    candidates = sorted(gdir.glob("*.pt"))
    if candidates:
        if global_model:
            want = gdir / f"{global_model}.pt"
            if want.exists():
                return "rnn", "global", want
        metrics_csv = models_dir / label / "model_metrics.csv"
        if metrics_csv.exists():
            m = pd.read_csv(metrics_csv).sort_values("mae_minutes")
            best = gdir / f"{m.iloc[0]['model']}.pt"
            if best.exists():
                return "rnn", "global", best
        return "rnn", "global", candidates[0]

    # No torch models -> try a boosted-tree pickle.
    tree_candidates = sorted(gdir.glob("*.pkl"))
    if tree_candidates:
        return "boosted_tree", "global_tabular", tree_candidates[0]

    raise FileNotFoundError(f"No models (.pt or .pkl) found in {gdir}")


def predict_window(model, ck, window_df: pd.DataFrame, hosp_idx: int, device) -> float:
    """RNN forward pass on a scaled lookback window. Returns the model's core
    output in real units (an absolute wait, or a delta if target_mode='delta')."""
    feats = window_df[ck["feature_cols"]].to_numpy(dtype=np.float32)
    mean = np.asarray(ck["feature_scaler_mean"], dtype=np.float32)
    scale = np.asarray(ck["feature_scaler_scale"], dtype=np.float32)
    Xs = (feats - mean) / scale
    xt = torch.tensor(Xs[None, ...], dtype=torch.float32, device=device)
    ht = torch.tensor([hosp_idx], dtype=torch.long, device=device)
    with torch.no_grad():
        ps = float(model(xt, ht).cpu().numpy()[0])
    return ps * ck["target_scaler_scale"] + ck["target_scaler_mean"]


def predict_window_tree(model, ck, window_df: pd.DataFrame, hospital: str) -> float:
    """Boosted-tree forward pass. Tabularizes the LAST window row over the tree's
    base feature columns plus a hospital one-hot (same layout as training), then
    predicts. Returns the core output (absolute, or a delta if target_mode='delta')."""
    base_cols = ck["base_feature_cols"]
    last = window_df[base_cols].to_numpy(dtype=np.float32)[-1]
    hosp_to_id = ck["hospital_to_id"]
    one_hot = np.zeros(len(hosp_to_id), dtype=np.float32)
    hidx = hosp_to_id.get(hospital)
    if hidx is not None:
        one_hot[int(hidx)] = 1.0
    x = np.concatenate([last, one_hot])[None, :]
    return float(model.predict(x)[0])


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


def _load_horizon_info(models_dir: Path, h: int, scope: str, global_model, device) -> tuple:
    """Discover and sample-load one horizon's model; return (family, mode, payload, sample_ck, lookback)."""
    family, mode, payload = discover_models(models_dir, horizon_label(h), scope, global_model)
    if family == "boosted_tree":
        sample = load_tree_checkpoint(payload)[1]
    elif mode == "per_hospital":
        sample = load_checkpoint(next(iter(payload.values())), device)[1]
    else:
        sample = load_checkpoint(payload, device)[1]
    return family, mode, payload, sample


def run_once(args, device) -> tuple:
    models_dir = Path(args.models_dir)
    compare_dir = Path(args.compare_dir) if getattr(args, "compare_dir", None) else None
    target = args.target

    # Load primary model set per horizon.
    horizon_models: Dict[str, dict] = {}
    horizon_compare: Dict[str, dict] = {}  # optional secondary model set
    lookback = None
    required_feat_cols: set = set()
    for h in args.horizons:
        label = horizon_label(h)
        family, mode, payload, sample = _load_horizon_info(models_dir, h, args.scope, args.global_model, device)
        required_feat_cols.update(sample.get("feature_cols") or sample.get("base_feature_cols", []))
        lookback = sample["lookback"]
        horizon_models[label] = {"family": family, "mode": mode, "payload": payload, "horizon_steps": h}

        if compare_dir:
            try:
                fam2, mod2, pay2, samp2 = _load_horizon_info(compare_dir, h, args.scope, args.global_model, device)
                required_feat_cols.update(samp2.get("feature_cols") or samp2.get("base_feature_cols", []))
                horizon_compare[label] = {"family": fam2, "mode": mod2, "payload": pay2, "horizon_steps": h}
                print(f"  Compare model loaded for {label}", file=sys.stderr)
            except FileNotFoundError:
                print(f"  No compare model for {label} in {compare_dir}, skipping.", file=sys.stderr)

    if lookback is None:
        raise RuntimeError("No models loaded.")

    need = lookback + 16  # window + headroom for 3h rolling / lags
    n_fetch = max(args.snapshots, need)
    prepared, live_update, n_arch, n_live = build_recent_frame(
        target, n_fetch, args.timeout, args.workers,
        live_csv=args.live_csv, history_csv=args.history_csv,
        live_json_file=args.live_json_file, api_url=args.api_url,
    )
    seed_label = "local-history-csv" if args.history_csv else "network-archive"
    live_label = "local-file" if args.live_json_file else "live-api"
    print(f"Seeded {n_arch} {seed_label} rows + {n_live} {live_label} rows; live update={live_update}", file=sys.stderr)

    # Seasonal priors: prefer an explicit --baselines-file, else the one in the
    # models dir. The boosted-tree registry has no baselines of its own, so the
    # backend can point it at the shared file trained on the same data.
    baselines_path = Path(args.baselines_file) if args.baselines_file else (models_dir / "seasonal_baselines.json")
    baselines = None
    if baselines_path.exists():
        baselines = json.loads(baselines_path.read_text(encoding="utf-8"))
        prepared = apply_seasonal_baselines(prepared, baselines)
    else:
        print(f"  Warning: no seasonal baselines at {baselines_path}; using window-computed baselines.", file=sys.stderr)

    # Cache loaded models so we don't reload per hospital.
    cache: Dict[Path, tuple] = {}

    def get_model(path: Path, family: str):
        if path not in cache:
            cache[path] = load_tree_checkpoint(path) if family == "boosted_tree" else load_checkpoint(path, device)
        return cache[path]

    # Window-validity check uses every feature any loaded model needs (intersected
    # with what the prepared frame actually has now). The horizon-specific seasonal
    # columns are added per-window later, so exclude them here.
    seasonal_window_cols = {"target_seasonal_baseline", "seasonal_expected_change"}
    feat_cols = [c for c in prepared.columns
                 if c in required_feat_cols and c not in seasonal_window_cols]
    if not feat_cols:  # fall back to the base RNN features
        feat_cols = build_feature_cols(prepared, target)
    live_ts = pd.to_datetime(live_update, errors="coerce", dayfirst=True)

    hospitals = sorted(prepared["hospital"].unique())
    out_hospitals = []
    flat_rows = []
    flat_records = []  # backend-friendly per-(hospital,horizon) records (task output shape)
    is_live = args.live_json_file is None  # real-time API vs. offline file replay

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

        def _run_one(info: dict, hosp: str, win: pd.DataFrame) -> tuple:
            """Run one model for one hospital. Returns (pred, std, model_name, path_str)."""
            fam, mod, pay = info["family"], info["mode"], info["payload"]
            if fam != "boosted_tree" and mod == "per_hospital":
                p = pay.get(safe_name(hosp))
                if p is None:
                    return None, None, None, None
                mdl, ck_ = get_model(p, fam)
                hidx = 0
            else:
                p = pay
                mdl, ck_ = get_model(p, fam)
                hidx = int(ck_["hospital_to_id"].get(hosp, 0))
            fc = ck_.get("feature_cols") or ck_.get("base_feature_cols", [])
            tm = ck_.get("target_mode", "absolute")
            sc = "per_hospital" if (fam != "boosted_tree" and mod == "per_hospital") else "global"
            ar = "hist_gradient_boosting" if fam == "boosted_tree" else ck_.get("model_type", "rnn")
            mname = f"{sc}_{ar}_{tm}"
            w = win
            if "seasonal_expected_change" in fc:
                w = add_window_seasonal_delta(win, hosp, target, info["horizon_steps"], baselines)
            core = predict_window_tree(mdl, ck_, w, hosp) if fam == "boosted_tree" else predict_window(mdl, ck_, w, hidx, device)
            p_abs = max(0.0, float(current_val + core if tm == "delta" else core))
            std_ = float(ck_.get("val_residual_std", 0.0))
            return p_abs, std_, mname, str(p)

        forecasts = {}
        model_name = None
        CI_Z = 1.28  # 80% confidence interval
        for label, info in horizon_models.items():
            pred_p, std_p, mname_p, path_p = _run_one(info, hospital, window)
            if pred_p is None:
                continue

            # Compare with secondary model if available; pick lower val_residual_std.
            chosen_pred, chosen_std, chosen_name, chosen_path = pred_p, std_p, mname_p, path_p
            alt_name, alt_std = None, None
            if label in horizon_compare:
                pred_c, std_c, mname_c, _ = _run_one(horizon_compare[label], hospital, window)
                if pred_c is not None:
                    alt_name, alt_std = mname_p, std_p  # label the one NOT chosen
                    if std_c < std_p:
                        chosen_pred, chosen_std, chosen_name = pred_c, std_c, mname_c
                        alt_name, alt_std = mname_p, std_p
                    else:
                        alt_name, alt_std = mname_c, std_c

            pred = chosen_pred
            std  = chosen_std
            model_name = chosen_name
            lo = max(0.0, pred - CI_Z * std)
            hi = pred + CI_Z * std
            state_idx = int(pressure_state(np.array([pred]))[0])
            forecasts[label] = {
                "horizon_minutes": info["horizon_steps"] * 15,
                "predicted_minutes": round(pred, 1),
                "predicted_state": STATE_LABELS[state_idx],
                "delta_vs_now_minutes": round(pred - current_val, 1),
                "trend": "rising" if pred > current_val + 2 else ("falling" if pred < current_val - 2 else "stable"),
                "ci80_lower_minutes": round(lo, 1),
                "ci80_upper_minutes": round(hi, 1),
                "confidence": confidence_label(std),
                "model_chosen": chosen_name,
                "model_chosen_std": round(std, 3),
                **({"model_alt": alt_name, "model_alt_std": round(alt_std, 3)} if alt_name else {}),
            }
            flat_rows.append({
                "hospital": hospital, "horizon": label,
                "current_minutes": round(current_val, 1), "current_state": current_state,
                "predicted_minutes": round(pred, 1), "predicted_state": STATE_LABELS[state_idx],
                "ci80_lower": round(lo, 1), "ci80_upper": round(hi, 1),
                "confidence": confidence_label(std), "model": model_name,
            })
            flat_records.append({
                "hospital": hospital,
                "source_update_time": live_update,
                "target": target,
                "prediction_horizon": f"+{label}",
                "current_value_minutes": round(current_val, 1),
                "predicted_value_minutes": round(pred, 1),
                "current_pressure_state": current_state,
                "predicted_pressure_state": STATE_LABELS[state_idx],
                "model_name": model_name,
                "model_path": chosen_path,
                "is_live": is_live,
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
    summary = {
        "hospitals_processed": len(hospitals),
        "hospitals_predicted": len(out_hospitals),
        "hospitals_skipped": len(hospitals) - len(out_hospitals),
    }
    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_update_time": live_update,
        "target": target,
        "target_description": "t3p95_minutes: 95th-percentile wait for semi-urgent (triage cat 3) A&E cases, used as an ED pressure proxy.",
        "horizons": [horizon_label(h) for h in args.horizons],
        "state_labels": STATE_LABELS,
        "is_live": is_live,
        "live_source": "local-file-replay" if args.live_json_file else "ha-realtime-api",
        "context_seed": "local-history-csv" if args.history_csv else "network-archive",
        "data_note": "A&E wait-time data is real (HK Hospital Authority). Forecasts are model predictions with empirical 95% intervals from validation residuals.",
        "freshness": {
            "anchor": "Each forecast is anchored on the most recent contiguous window per hospital (see current.as_of).",
            "median_anchor_lag_minutes": median_lag,
            "note": ("The public archive lags the live feed by ~a day, so a cold start anchors on the last "
                     "archived contiguous window. Run fetch_ae_live.py --loop to accumulate live "
                     "history and pass --live-csv for forecasts anchored at the true current minute."),
        },
        "summary": summary,
        "system": system,
        "hospitals": out_hospitals,
    }
    return payload, flat_rows, flat_records


def write_outputs(payload: dict, flat_rows: List[dict], flat_records: List[dict],
                  out_dir: Path, flat_out: str | None = None):
    out_dir.mkdir(parents=True, exist_ok=True)
    latest = out_dir / "latest.json"
    # Atomic write: use a temp file + os.replace so the backend never reads a partially-written file
    fd, tmp_path = tempfile.mkstemp(dir=out_dir, prefix=".latest_tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tf:
            json.dump(payload, tf, indent=2)
        os.replace(tmp_path, latest)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise

    stamp = payload["generated_at_utc"].replace(":", "").replace("-", "")
    (out_dir / f"prediction_{stamp}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if flat_rows:
        flat_csv = out_dir / "latest_predictions.csv"
        with flat_csv.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(flat_rows[0].keys()))
            writer.writeheader()
            writer.writerows(flat_rows)
    print(f"Wrote {latest} ({len(payload['hospitals'])} hospitals, horizons {payload['horizons']})", file=sys.stderr)

    # Optional flat per-(hospital,horizon) record list in the backend-friendly shape.
    if flat_out:
        fp = Path(flat_out)
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(json.dumps(flat_records, indent=2), encoding="utf-8")
        print(f"Wrote {fp} ({len(flat_records)} flat records)", file=sys.stderr)

    s = payload["summary"]
    print(
        f"Summary: processed={s['hospitals_processed']} "
        f"predicted={s['hospitals_predicted']} skipped={s['hospitals_skipped']} "
        f"| horizons={payload['horizons']} is_live={payload['is_live']} "
        f"| output={latest}" + (f", {flat_out}" if flat_out else ""),
        file=sys.stderr,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="FlowGuard real-time per-hospital A&E pressure inference.")
    parser.add_argument("--models-dir", default=DEFAULT_MODELS_DIR,
                        help="Primary model directory (per-horizon RNN .pt or .pkl).")
    parser.add_argument("--compare-dir", default=None,
                        help="Secondary model directory to compare against. For each hospital+horizon "
                             "the model with the lower val_residual_std is used.")
    parser.add_argument("--baselines-file", default=None,
                        help="Seasonal baselines JSON (defaults to <models-dir>/seasonal_baselines.json). "
                             "Use the shared file for model dirs that lack their own (e.g. the boosted-tree registry).")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    parser.add_argument("--target", default="t3p95_minutes")
    parser.add_argument("--horizons", type=int, nargs="+", default=DEFAULT_HORIZONS,
                        help="Horizons in 15-min steps to serve (must have trained models).")
    parser.add_argument("--scope", choices=["auto", "per_hospital", "global"], default="auto",
                        help="Which models to use. auto=per-hospital if available else global.")
    parser.add_argument("--global-model", default=None, choices=["lstm", "gru", "bilstm"],
                        help="Force a specific global architecture (scope=global/auto fallback).")
    parser.add_argument("--snapshots", type=int, default=48, help="Recent snapshots to seed the lookback window.")
    parser.add_argument("--api-url", default=DEFAULT_API_URL, help="Live A&E feed URL (default: HA aedwtdata2-en.json).")
    parser.add_argument("--live-json-file", default=None,
                        help="OFFLINE TEST MODE: read the live snapshot from a saved aedwtdata2-en.json instead of the API.")
    parser.add_argument("--history-csv", default=None,
                        help=("Seed the lookback window from this LOCAL historical CSV tail instead of fetching the "
                              f"network archive (offline-friendly fallback context, e.g. {DEFAULT_HISTORY_CSV})."))
    parser.add_argument("--live-csv", default=None, help="Optional accumulated live buffer CSV (from fetch_ae_live.py --loop) for true current-minute anchoring.")
    parser.add_argument("--flat-out", default=None,
                        help="Also write a flat per-(hospital,horizon) JSON record list to this path (backend-friendly shape).")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--loop", action="store_true", help="Keep serving on an interval.")
    parser.add_argument("--interval", type=int, default=900, help="Loop interval seconds (default 900=15m).")
    args = parser.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    out_dir = Path(args.out_dir)

    while True:
        try:
            payload, flat_rows, flat_records = run_once(args, device)
            write_outputs(payload, flat_rows, flat_records, out_dir, args.flat_out)
        except Exception as e:  # noqa: BLE001
            print(f"Inference failed: {e}", file=sys.stderr)
            if not args.loop:
                return 1
        if not args.loop:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
