#!/usr/bin/env python3
"""
FlowGuard per-hospital accuracy evaluation.

Feeds the real HK HA A&E feed (the same feed `fetch_ae_live.py` serves live, here
using its held-out recent history so the outcomes are known) through each
hospital's trained GRU model and measures, PER HOSPITAL and PER HORIZON:

  - MAE / RMSE in minutes
  - pressure-state accuracy (4 states) vs naive persistence
  - DIRECTION accuracy over the window: fall / no-change / rise
    (with per-class recall, i.e. how often a real rise/fall is caught)
  - the model's confidence level (from its validation residual std)

Why a backtest: you cannot score a forecast until its horizon actually arrives,
so we evaluate on the chronological hold-out test split (recent, unseen by the
model) of the identical feed that runs live.

Output: data/processed/per_hospital_accuracy.csv (+ printed tables).
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import torch

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from train_forecast_models import (  # noqa: E402
    prepare_dataframe, build_feature_cols, make_sequences_by_hospital,
    chronological_split, SequenceRegressor, predict_model, pressure_state,
    horizon_label, safe_name, STATE_THRESHOLDS, STATE_LABELS,
)

DIR_LABELS = ["fall", "no_change", "rise"]


def dir_class(delta, band):
    d = np.ones(len(delta), dtype=int)        # 1 = no_change
    d[delta > band] = 2                         # rise
    d[delta < -band] = 0                        # fall
    return d


def confidence_label(std):
    return "high" if std < 8 else ("medium" if std < 16 else "low")


def load_ph_model(path, device):
    ck = torch.load(path, map_location=device, weights_only=False)
    m = SequenceRegressor(ck["n_cont_features"], ck["n_hospitals"], ck["model_type"],
                          hidden_size=ck["hidden_size"]).to(device)
    m.load_state_dict(ck["model_state_dict"]); m.eval()
    return m, ck


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="data/raw/ae_history_detailed.csv")
    ap.add_argument("--target", default="t3p95_minutes")
    ap.add_argument("--horizons", type=int, nargs="+", default=[4, 12])
    ap.add_argument("--lookback", type=int, default=8)
    ap.add_argument("--band", type=float, default=5.0,
                    help="No-change band in minutes: |Δ|<=band counts as no_change.")
    ap.add_argument("--models-dir", default="data/processed/ae_forecast_outputs")
    ap.add_argument("--out", default="data/processed/per_hospital_accuracy.csv")
    args = ap.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    df, hospital_to_id, _ = prepare_dataframe(args.csv, args.target)
    feature_cols = build_feature_cols(df, args.target)
    nf = len(feature_cols)
    band = args.band

    all_rows = []
    for hz in args.horizons:
        label = horizon_label(hz)
        ph_dir = Path(args.models_dir) / label / "models" / "per_hospital"
        print(f"\n================= Horizon +{label}  (no-change band ±{band:.0f} min) =================")
        header = (f"{'hospital':40s} {'n':>5} {'MAE':>6} {'state_acc':>9} {'naive':>6} "
                  f"{'dir_acc':>7} {'rise_rec':>8} {'fall_rec':>8} {'conf':>6}")
        print(header)
        agg_dir_actual = []
        agg_dir_pred = []
        for hospital in sorted(hospital_to_id):
            mpath = ph_dir / f"{safe_name(hospital)}.pt"
            if not mpath.exists():
                continue
            sub = df[df["hospital"] == hospital]
            X, h, y, meta = make_sequences_by_hospital(sub, args.target, feature_cols, args.lookback, hz)
            if len(X) < 200:
                continue
            (_, _, _, _), (_, _, _, _), (Xte, hte, yte, mte) = chronological_split(X, np.zeros_like(h), y, meta)
            if len(Xte) < 30:
                continue
            m, ck = load_ph_model(mpath, device)
            fmean = np.array(ck["feature_scaler_mean"], np.float32)
            fscale = np.array(ck["feature_scaler_scale"], np.float32)
            Xs = ((Xte.reshape(-1, nf) - fmean) / fscale).reshape(Xte.shape).astype(np.float32)
            p = predict_model(m, Xs, hte, device)
            pred = p * ck["target_scaler_scale"] + ck["target_scaler_mean"]
            pred = np.clip(pred, 0, None)

            cur = mte["current_target_value"].astype(float).values
            act = yte.astype(float)
            mae = np.abs(act - pred).mean()
            rmse = np.sqrt(((act - pred) ** 2).mean())
            sacc = (pressure_state(pred) == pressure_state(act)).mean()
            nacc = (pressure_state(cur) == pressure_state(act)).mean()

            da = dir_class(act - cur, band)
            dp = dir_class(pred - cur, band)
            dir_acc = (da == dp).mean()
            rise_rec = (dp[da == 2] == 2).mean() if (da == 2).any() else float("nan")
            fall_rec = (dp[da == 0] == 0).mean() if (da == 0).any() else float("nan")
            nochg_rec = (dp[da == 1] == 1).mean() if (da == 1).any() else float("nan")
            conf = confidence_label(float(ck.get("val_residual_std", 0.0)))
            agg_dir_actual.append(da); agg_dir_pred.append(dp)

            print(f"{hospital:40s} {len(act):>5} {mae:>6.2f} {sacc:>9.3f} {nacc:>6.3f} "
                  f"{dir_acc:>7.3f} {rise_rec:>8.3f} {fall_rec:>8.3f} {conf:>6}")
            all_rows.append({
                "horizon": label, "hospital": hospital, "n_test": int(len(act)),
                "mae_minutes": round(float(mae), 3), "rmse_minutes": round(float(rmse), 3),
                "state_acc": round(float(sacc), 3), "naive_state_acc": round(float(nacc), 3),
                "direction_acc": round(float(dir_acc), 3),
                "rise_recall": round(float(rise_rec), 3), "fall_recall": round(float(fall_rec), 3),
                "nochange_recall": round(float(nochg_rec), 3),
                "confidence": conf,
                "val_residual_std": round(float(ck.get("val_residual_std", 0.0)), 3),
            })

        # horizon-level direction summary
        if agg_dir_actual:
            da = np.concatenate(agg_dir_actual); dp = np.concatenate(agg_dir_pred)
            print(f"\n  Overall +{label}: direction_acc={ (da==dp).mean():.3f} | "
                  f"rise_recall={ (dp[da==2]==2).mean():.3f} | "
                  f"fall_recall={ (dp[da==0]==0).mean():.3f} | "
                  f"nochange_recall={ (dp[da==1]==1).mean():.3f}")
            print("  Direction mix (actual): " + ", ".join(
                f"{DIR_LABELS[c]} {100*(da==c).mean():.0f}%" for c in (0, 1, 2)))

    out = pd.DataFrame(all_rows)
    out.to_csv(args.out, index=False)
    if not out.empty:
        print("\n===== Mean across hospitals =====")
        g = out.groupby("horizon").agg(
            mae=("mae_minutes", "mean"), state_acc=("state_acc", "mean"),
            naive=("naive_state_acc", "mean"), dir_acc=("direction_acc", "mean"),
            rise_rec=("rise_recall", "mean"), fall_rec=("fall_recall", "mean")).round(3)
        print(g.to_string())
    print(f"\nSaved {args.out}")


if __name__ == "__main__":
    main()
