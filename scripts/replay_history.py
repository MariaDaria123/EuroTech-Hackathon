#!/usr/bin/env python3
"""
FlowGuard historical replay — walk through ae_history_detailed.csv one
15-minute snapshot at a time.

Every --interval seconds (default 180 = 3 min real-time) the script
advances to the next historical snapshot, runs both GRU and BT inference,
picks the more confident model per hospital, and writes latest.json.

The frontend detects the generated_at_utc change and shows the
"new prediction" notification.

Usage:
    python scripts/replay_history.py
    python scripts/replay_history.py --start "4/9/2026 8:00AM" --interval 180
    python scripts/replay_history.py --start "4/9/2026 8:00AM" --steps 40
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import torch

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT   = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

from train_forecast_models import (
    prepare_from_frame, add_wait_delta_features, pressure_state,
    STATE_LABELS, horizon_label, safe_name,
)
from predict_live import (
    confidence_label, load_checkpoint, load_tree_checkpoint,
    discover_models, predict_window, predict_window_tree,
    apply_seasonal_baselines, latest_window, add_window_seasonal_delta,
    write_outputs, _load_horizon_info,
)

RAW_COLS = [
    "source_update_time", "hospital",
    "t1wt_minutes", "t2wt_minutes",
    "t3p50_minutes", "t3p95_minutes",
    "t45p50_minutes", "t45p95_minutes",
    "manage_t1_case", "manage_t2_case",
]

CI_Z = 1.28  # 80% confidence interval


def _csv_snap_to_api_json(rows: list[dict], update_time: str) -> dict:
    """Convert a list of CSV-format rows (one per hospital) to the raw HA API
    JSON format so predict_live's load_snapshot_file can parse them."""
    def mins_to_str(v, unit="minutes"):
        try:
            n = int(float(v))
            return f"{n} {unit}" if n > 0 else f"0 {unit[:-1]}"
        except (TypeError, ValueError):
            return f"0 {unit[:-1]}"

    return {
        "updateTime": update_time,
        "waitTime": [
            {
                "hospName":      r.get("hospital", ""),
                "t1wt":          mins_to_str(r.get("t1wt_minutes"), "minutes"),
                "manageT1case":  str(r.get("manage_t1_case", "N")),
                "t2wt":          "less than 15 minutes",
                "manageT2case":  str(r.get("manage_t2_case", "N")),
                "t3p50":         mins_to_str(r.get("t3p50_minutes"), "minutes"),
                "t3p95":         mins_to_str(r.get("t3p95_minutes"), "minutes"),
                "t45p50":        mins_to_str(r.get("t45p50_minutes") or 0, "hours"),
                "t45p95":        mins_to_str(r.get("t45p95_minutes") or 0, "hours"),
            }
            for r in rows if r.get("hospital")
        ],
    }


def _run_inference_for_snapshot(
    df_history: pd.DataFrame,
    current_ts: pd.Timestamp,
    snap_str: str,
    horizon_models: dict,
    horizon_compare: dict,
    baselines: dict | None,
    lookback: int,
    required_feat_cols: set,
    target: str,
    cache: dict,
    device,
) -> tuple[list, list]:
    """Run GRU vs BT comparison for one historical snapshot. Returns (out_hospitals, flat_rows)."""

    # Context = all rows strictly before current snapshot
    ctx_df = df_history[df_history["ts"] < current_ts][RAW_COLS].copy()

    # Live = only the rows for this snapshot, saved as temp API JSON
    snap_rows = df_history[df_history["ts"] == current_ts][RAW_COLS].to_dict("records")
    if not snap_rows:
        return [], []

    api_payload = _csv_snap_to_api_json(snap_rows, snap_str)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as tmp:
        json.dump(api_payload, tmp)
        tmp_path = tmp.name

    try:
        from fetch_ae_live import load_snapshot_file
        live_rows = load_snapshot_file(tmp_path)
    finally:
        Path(tmp_path).unlink(missing_ok=True)

    # Combine context + live
    ctx_rows = ctx_df.to_dict("records")
    combined = [{k: r.get(k) for k in RAW_COLS} for r in (ctx_rows + live_rows)]
    raw = pd.DataFrame(combined, columns=RAW_COLS)
    raw = raw.dropna(subset=["source_update_time", "hospital"])
    raw = raw.drop_duplicates(subset=["source_update_time", "hospital"], keep="last")

    if raw.empty:
        return [], []

    try:
        prepared, _, _ = prepare_from_frame(raw, target)
        prepared = add_wait_delta_features(prepared)
        if baselines:
            prepared = apply_seasonal_baselines(prepared, baselines)
    except Exception as e:
        print(f"  prepare_from_frame failed at {snap_str}: {e}", file=sys.stderr)
        return [], []

    seasonal_cols = {"target_seasonal_baseline", "seasonal_expected_change"}
    feat_cols = [c for c in prepared.columns if c in required_feat_cols and c not in seasonal_cols]

    def get_model(path, family):
        if path not in cache:
            cache[path] = load_tree_checkpoint(path) if family == "boosted_tree" else load_checkpoint(path, device)
        return cache[path]

    def _run_one(info, hosp, win):
        fam, mod, pay = info["family"], info["mode"], info["payload"]
        if fam != "boosted_tree" and mod == "per_hospital":
            p = pay.get(safe_name(hosp))
            if p is None: return None, None, None
            mdl, ck_ = get_model(p, fam); hidx = 0
        else:
            p = pay; mdl, ck_ = get_model(p, fam)
            hidx = int(ck_["hospital_to_id"].get(hosp, 0))
        fc  = ck_.get("feature_cols") or ck_.get("base_feature_cols", [])
        tm  = ck_.get("target_mode", "absolute")
        sc  = "per_hospital" if (fam != "boosted_tree" and mod == "per_hospital") else "global"
        ar  = "hist_gradient_boosting" if fam == "boosted_tree" else ck_.get("model_type", "rnn")
        mn  = f"{sc}_{ar}_{tm}"
        w   = win
        if "seasonal_expected_change" in fc:
            w = add_window_seasonal_delta(win, hosp, target, info["horizon_steps"], baselines)
        core = predict_window_tree(mdl, ck_, w, hosp) if fam == "boosted_tree" else predict_window(mdl, ck_, w, hidx, device)
        return core, float(ck_.get("val_residual_std", 0.0)), mn

    out_hospitals, flat_rows = [], []

    for hospital in sorted(prepared["hospital"].unique()):
        g      = prepared[prepared["hospital"] == hospital]
        window = latest_window(g, lookback, feat_cols)
        if window is None:
            continue

        last_row    = window.iloc[-1]
        current_val = float(last_row[target])
        cur_state   = STATE_LABELS[int(pressure_state(np.array([current_val]))[0])]
        as_of       = pd.Timestamp(last_row["timestamp"]).isoformat()

        forecasts  = {}
        model_name = None

        for label, info in horizon_models.items():
            core_p, std_p, mname_p = _run_one(info, hospital, window)
            if core_p is None: continue
            tmode_p = info["family"]  # will recalculate from ck
            # Reconstruct abs prediction (delta or absolute)
            fam_p, mod_p, pay_p = info["family"], info["mode"], info["payload"]
            path_p = pay_p.get(safe_name(hospital)) if (fam_p != "boosted_tree" and mod_p == "per_hospital") else pay_p
            _, ck_p = get_model(path_p, fam_p)
            tmode_p = ck_p.get("target_mode", "absolute")
            pred_p = max(0.0, float(current_val + core_p if tmode_p == "delta" else core_p))

            chosen_pred, chosen_std, chosen_name = pred_p, std_p, mname_p
            alt_name, alt_std = None, None

            if label in horizon_compare:
                core_c, std_c, mname_c = _run_one(horizon_compare[label], hospital, window)
                if core_c is not None:
                    fam_c, mod_c, pay_c = horizon_compare[label]["family"], horizon_compare[label]["mode"], horizon_compare[label]["payload"]
                    path_c = pay_c.get(safe_name(hospital)) if (fam_c != "boosted_tree" and mod_c == "per_hospital") else pay_c
                    _, ck_c = get_model(path_c, fam_c)
                    tmode_c = ck_c.get("target_mode", "absolute")
                    pred_c = max(0.0, float(current_val + core_c if tmode_c == "delta" else core_c))
                    if std_c < std_p:
                        chosen_pred, chosen_std, chosen_name = pred_c, std_c, mname_c
                        alt_name, alt_std = mname_p, std_p
                    else:
                        alt_name, alt_std = mname_c, std_c

            pred = chosen_pred; std = chosen_std; model_name = chosen_name
            lo   = max(0.0, pred - CI_Z * std); hi = pred + CI_Z * std
            sidx = int(pressure_state(np.array([pred]))[0])
            delta = round(pred - current_val, 1)

            forecasts[label] = {
                "horizon_minutes":    info["horizon_steps"] * 15,
                "predicted_minutes":  round(pred, 1),
                "predicted_state":    STATE_LABELS[sidx],
                "delta_vs_now_minutes": delta,
                "trend":              "rising" if delta > 2 else ("falling" if delta < -2 else "stable"),
                "ci80_lower_minutes": round(lo, 1),
                "ci80_upper_minutes": round(hi, 1),
                "confidence":         confidence_label(std),
                "model_chosen":       chosen_name,
                "model_chosen_std":   round(std, 3),
                **({"model_alt": alt_name, "model_alt_std": round(alt_std, 3)} if alt_name else {}),
            }
            flat_rows.append({
                "hospital": hospital, "horizon": label,
                "current_minutes": round(current_val, 1), "current_state": cur_state,
                "predicted_minutes": round(pred, 1), "predicted_state": STATE_LABELS[sidx],
                "ci80_lower": round(lo, 1), "ci80_upper": round(hi, 1),
                "confidence": confidence_label(std), "model": model_name,
            })

        out_hospitals.append({
            "hospital": hospital,
            "current":  {"minutes": round(current_val, 1), "state": cur_state, "as_of": as_of, "anchor_lag_minutes": 0},
            "forecasts": forecasts,
            "model":    model_name,
        })

    return out_hospitals, flat_rows


def main() -> int:
    parser = argparse.ArgumentParser(description="FlowGuard historical replay.")
    parser.add_argument("--history-csv",    default=str(REPO_ROOT / "data/raw/ae_history_detailed.csv"))
    parser.add_argument("--models-dir",     default=str(REPO_ROOT / "data/processed/model_registry/gru_delta_v1"))
    parser.add_argument("--compare-dir",    default=str(REPO_ROOT / "data/processed/model_registry/boosted_tree_delta_v1"))
    parser.add_argument("--baselines-file", default=str(REPO_ROOT / "data/processed/ae_forecast_outputs/seasonal_baselines.json"))
    parser.add_argument("--horizons", type=int, nargs="+", default=[4, 12])
    parser.add_argument("--target",   default="t3p95_minutes")
    parser.add_argument("--out-dir",  default=str(REPO_ROOT / "data/processed/predictions"))
    parser.add_argument("--start",    default="13/10/2025 0:00AM",
                        help="Historical start in D/M/YYYY format (default: start of training dataset, 13 Oct 2025). "
                             "The script auto-skips the first ~10 h while the model lookback fills up.")
    parser.add_argument("--interval", type=int, default=180,
                        help="Real-time seconds between steps (default 180 = 3 min)")
    parser.add_argument("--steps",    type=int, default=0,
                        help="Max steps to run (0 = loop until end of history)")
    args = parser.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    print("Loading history CSV...", file=sys.stderr)
    df = pd.read_csv(args.history_csv, usecols=lambda c: c in set(RAW_COLS))
    df["ts"] = pd.to_datetime(df["source_update_time"], dayfirst=True, errors="coerce")
    df = df.dropna(subset=["ts"]).sort_values("ts")
    print(f"  {len(df)} rows, {df['ts'].nunique()} snapshots  "
          f"({df['ts'].min()} → {df['ts'].max()})", file=sys.stderr)

    all_snaps = df["ts"].drop_duplicates().sort_values().reset_index(drop=True)

    start_ts = pd.to_datetime(args.start, dayfirst=True, errors="coerce")
    if pd.isna(start_ts):
        print(f"Could not parse --start '{args.start}'", file=sys.stderr)
        return 1
    start_idx = int(all_snaps.searchsorted(start_ts))
    print(f"  Replay starts at index {start_idx}: {all_snaps.iloc[start_idx]}", file=sys.stderr)

    # Load models
    print("Loading models...", file=sys.stderr)
    horizon_models, horizon_compare = {}, {}
    lookback = None
    required_feat_cols: set = set()

    for h in args.horizons:
        label = horizon_label(h)
        fam, mod, pay, samp = _load_horizon_info(Path(args.models_dir), h, "auto", None, device)
        required_feat_cols.update(samp.get("feature_cols") or samp.get("base_feature_cols", []))
        lookback = samp["lookback"]
        horizon_models[label] = {"family": fam, "mode": mod, "payload": pay, "horizon_steps": h}
        if args.compare_dir:
            try:
                fam2, mod2, pay2, samp2 = _load_horizon_info(Path(args.compare_dir), h, "auto", None, device)
                required_feat_cols.update(samp2.get("feature_cols") or samp2.get("base_feature_cols", []))
                horizon_compare[label] = {"family": fam2, "mode": mod2, "payload": pay2, "horizon_steps": h}
                print(f"  Compare model loaded for +{label}", file=sys.stderr)
            except FileNotFoundError:
                pass

    if lookback is None:
        print("No models loaded.", file=sys.stderr); return 1

    baselines = None
    bp = Path(args.baselines_file)
    if bp.exists():
        baselines = json.loads(bp.read_text(encoding="utf-8"))

    cache: dict = {}
    out_dir = Path(args.out_dir)
    need    = lookback + 16

    step = start_idx
    n_steps = 0

    while step < len(all_snaps):
        current_ts = all_snaps.iloc[step]
        snap_str   = df[df["ts"] == current_ts]["source_update_time"].iloc[0]

        # Check we have enough context
        ctx_count = df[df["ts"] < current_ts]["source_update_time"].nunique()
        if ctx_count < need:
            print(f"  Insufficient context ({ctx_count}<{need}) at {snap_str}, skipping", file=sys.stderr)
            step += 1; continue

        print(f"\nStep {n_steps+1}  [{current_ts.strftime('%a %d %b %H:%M')}]", file=sys.stderr)

        out_hospitals, flat_rows = _run_inference_for_snapshot(
            df_history=df,
            current_ts=current_ts,
            snap_str=snap_str,
            horizon_models=horizon_models,
            horizon_compare=horizon_compare,
            baselines=baselines,
            lookback=lookback,
            required_feat_cols=required_feat_cols,
            target=args.target,
            cache=cache,
            device=device,
        )

        if not out_hospitals:
            print("  No hospitals predicted, skipping", file=sys.stderr)
            step += 1; continue

        # System roll-up
        system = {
            "hospitals_count": len(out_hospitals),
            "mean_current_minutes": round(float(np.mean([h["current"]["minutes"] for h in out_hospitals])), 1),
        }
        for label in horizon_models:
            vals = [h["forecasts"][label]["predicted_minutes"] for h in out_hospitals if label in h["forecasts"]]
            if vals:
                system[f"mean_forecast_{label}_minutes"] = round(float(np.mean(vals)), 1)

        payload = {
            "generated_at_utc":   datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source_update_time": snap_str,
            "replay_simulated_time": current_ts.strftime("%-d/%-m/%Y %H:%M"),
            "replay_step_index":  n_steps + 1,
            "replay_start_time":  args.start,
            "target":             args.target,
            "target_description": "t3p95_minutes: 95th-percentile wait for semi-urgent (triage cat 3) cases.",
            "horizons":           [horizon_label(h) for h in args.horizons],
            "state_labels":       STATE_LABELS,
            "is_live":            False,
            "live_source":        "historical-replay",
            "context_seed":       "historical-csv",
            "data_note":          (
                "Historical replay mode: each step is one 15-min A&E snapshot from HK Hospital Authority records "
                f"(replaying {current_ts.strftime('%d %b %Y')}). Data is real; time is simulated."
            ),
            "summary": {
                "hospitals_processed": len(out_hospitals),
                "hospitals_predicted": len(out_hospitals),
                "hospitals_skipped":   0,
            },
            "system":    system,
            "hospitals": out_hospitals,
        }

        write_outputs(payload, flat_rows, [], out_dir)
        print(f"  → {len(out_hospitals)} hospitals  "
              f"mean now={system['mean_current_minutes']}m  "
              f"horizons={list(horizon_models.keys())}",
              file=sys.stderr)

        n_steps += 1
        step     += 1

        if args.steps and n_steps >= args.steps:
            print(f"\nReached --steps {args.steps}, stopping.", file=sys.stderr)
            break

        if step < len(all_snaps):
            next_ts  = all_snaps.iloc[step]
            next_str = df[df["ts"] == next_ts]["source_update_time"].iloc[0]
            print(f"  sleeping {args.interval}s → next: {next_str}", file=sys.stderr)
            time.sleep(args.interval)

    print("Replay complete.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
