#!/usr/bin/env python3
"""
FlowGuard permutation feature importance — what drives surges (rises) and falls.

For a trained sequence model you can't read off "feature weights" like a tree, so
we use permutation importance: shuffle one feature channel across the test
windows, re-predict, and measure how much a metric degrades. We do this for three
metrics so we can see what matters for DIRECTION, not just average error:

  - MAE            (overall accuracy)
  - rise_recall    (catching surges)
  - fall_recall    (catching drops)

Higher value = more important (bigger degradation when the feature is scrambled).
Output: data/processed/feature_importance_<horizon>.csv (+ printed ranking).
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
    chronological_split, SequenceRegressor, predict_model, horizon_label,
)


def dir_recalls(actual, pred, cur, band):
    a_rise = (actual - cur) > band
    a_fall = (actual - cur) < -band
    p_rise = (pred - cur) > band
    p_fall = (pred - cur) < -band
    rr = (p_rise[a_rise]).mean() if a_rise.any() else np.nan
    fr = (p_fall[a_fall]).mean() if a_fall.any() else np.nan
    return float(rr), float(fr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="data/raw/ae_history_detailed.csv")
    ap.add_argument("--target", default="t3p95_minutes")
    ap.add_argument("--horizons", type=int, nargs="+", default=[4, 12])
    ap.add_argument("--lookback", type=int, default=8)
    ap.add_argument("--band", type=float, default=5.0)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--models-dir", default="data/processed/ae_forecast_outputs")
    args = ap.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    df, hosp_map, _ = prepare_dataframe(args.csv, args.target)
    fcols = build_feature_cols(df, args.target)
    nf = len(fcols)
    rng = np.random.RandomState(42)

    for hz in args.horizons:
        label = horizon_label(hz)
        ckpt = Path(args.models_dir) / label / "models" / "gru.pt"
        if not ckpt.exists():
            print(f"skip +{label}: no {ckpt}"); continue
        ck = torch.load(ckpt, map_location=device, weights_only=False)
        m = SequenceRegressor(ck["n_cont_features"], ck["n_hospitals"], ck["model_type"], hidden_size=ck["hidden_size"]).to(device)
        m.load_state_dict(ck["model_state_dict"]); m.eval()
        fmean = np.array(ck["feature_scaler_mean"], np.float32); fscale = np.array(ck["feature_scaler_scale"], np.float32)

        X, h, y, meta = make_sequences_by_hospital(df, args.target, fcols, args.lookback, hz)
        (_, _, _, _), (_, _, _, _), (Xte, hte, yte, mte) = chronological_split(X, h, y, meta)
        cur = mte["current_target_value"].astype(float).values

        def predict(Xin):
            Xs = ((Xin.reshape(-1, nf) - fmean) / fscale).reshape(Xin.shape).astype(np.float32)
            return predict_model(m, Xs, hte, device) * ck["target_scaler_scale"] + ck["target_scaler_mean"]

        base_pred = predict(Xte)
        base_mae = np.abs(yte - base_pred).mean()
        base_rr, base_fr = dir_recalls(yte, base_pred, cur, args.band)
        print(f"\n===== +{label} baseline: MAE {base_mae:.2f}  rise_recall {base_rr:.3f}  fall_recall {base_fr:.3f} =====")

        rows = []
        for j, fname in enumerate(fcols):
            d_mae = d_rr = d_fr = 0.0
            for _ in range(args.repeats):
                Xp = Xte.copy()
                perm = rng.permutation(len(Xp))
                Xp[:, :, j] = Xte[perm, :, j]           # scramble this feature across windows
                p = predict(Xp)
                d_mae += (np.abs(yte - p).mean() - base_mae)
                rr, fr = dir_recalls(yte, p, cur, args.band)
                d_rr += (base_rr - rr); d_fr += (base_fr - fr)
            rows.append({"feature": fname,
                         "imp_mae": round(d_mae / args.repeats, 4),
                         "imp_rise_recall": round(d_rr / args.repeats, 4),
                         "imp_fall_recall": round(d_fr / args.repeats, 4)})

        out = pd.DataFrame(rows)
        path = Path(args.models_dir) / f"feature_importance_{label}.csv"
        out.to_csv(path, index=False)
        print("Top features for RISES:")
        print(out.sort_values("imp_rise_recall", ascending=False).head(8).to_string(index=False))
        print("Top features for FALLS:")
        print(out.sort_values("imp_fall_recall", ascending=False).head(8).to_string(index=False))
        print(f"Saved {path}")


if __name__ == "__main__":
    main()
