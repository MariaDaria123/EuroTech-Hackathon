#!/usr/bin/env python3
"""
FlowGuard revamp A/B: does feeding the diurnal direction signal + a recall-aware
loss improve rise/fall recall vs the previous model?

Feature importance showed direction (rise/fall) is driven by time-of-day and the
per-hospital seasonal baselines. So we add an explicit, horizon-specific
"seasonal expected change" feature = (typical wait at the TARGET time) - (typical
wait now), per hospital/day-of-week/hour. We then compare, on identical splits:

  base                     : current feature set, Huber loss
  +seasonal_delta          : add the expected-change feature, Huber
  +seasonal_delta+quantile : add feature, train with pinball(τ) + rise-threshold

Reports rise/fall recall + precision, direction accuracy and MAE per horizon.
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
    chronological_split, predict_model, pressure_state, horizon_label,
)
from rise_recall_experiments import (  # noqa: E402
    make_scalers, train_gru, pinball, asym_huber, best_theta,
)
import torch.nn.functional as F  # noqa: E402


def huber_loss(p, t):
    return F.smooth_l1_loss(p, t)


def add_seasonal_delta(df, target, horizon_steps):
    """Per-row: expected wait at t+horizon minus expected wait now, using the
    (hospital, day_of_week, hour) seasonal baseline. Encodes the typical diurnal
    move over the forecast horizon."""
    df = df.copy()
    base = df.groupby(["hospital", "day_of_week", "hour_bucket"])[target].mean().rename("seas")
    tgt_time = df["timestamp"] + pd.Timedelta(minutes=15 * horizon_steps)
    key_now = list(zip(df["hospital"], df["day_of_week"], df["hour_bucket"]))
    key_tgt = list(zip(df["hospital"], tgt_time.dt.dayofweek, tgt_time.dt.hour))
    bmap = base.to_dict()
    gmean = float(df[target].mean())
    now_b = np.array([bmap.get(k, gmean) for k in key_now])
    tgt_b = np.array([bmap.get(k, gmean) for k in key_tgt])
    df["target_seasonal_baseline"] = tgt_b
    df["seasonal_expected_change"] = tgt_b - now_b
    return df


def metrics(actual, pred, cur, band, theta):
    a_rise = (actual - cur) > band; a_fall = (actual - cur) < -band
    p_rise = (pred - cur) > theta; p_fall = (pred - cur) < -band
    rr = (p_rise[a_rise]).mean() if a_rise.any() else np.nan
    fr = (p_fall[a_fall]).mean() if a_fall.any() else np.nan
    rprec = (a_rise[p_rise]).mean() if p_rise.any() else np.nan
    da = np.where(actual - cur > band, 2, np.where(actual - cur < -band, 0, 1))
    dp = np.where(pred - cur > theta, 2, np.where(pred - cur < -band, 0, 1))
    return {"rise_recall": round(float(rr), 3), "rise_prec": round(float(rprec), 3),
            "fall_recall": round(float(fr), 3), "dir_acc": round(float((da == dp).mean()), 3),
            "state_acc": round(float((pressure_state(pred) == pressure_state(actual)).mean()), 3),
            "mae": round(float(np.abs(actual - pred).mean()), 3)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="data/raw/ae_history_detailed.csv")
    ap.add_argument("--target", default="t3p95_minutes")
    ap.add_argument("--horizons", type=int, nargs="+", default=[4, 12])
    ap.add_argument("--lookback", type=int, default=8)
    ap.add_argument("--band", type=float, default=5.0)
    ap.add_argument("--tau", type=float, default=0.7)
    ap.add_argument("--epochs", type=int, default=18)
    ap.add_argument("--patience", type=int, default=4)
    ap.add_argument("--batch-size", type=int, default=256)
    ap.add_argument("--out", default="data/processed/revamp_compare.csv")
    args = ap.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    df, hosp_map, _ = prepare_dataframe(args.csv, args.target)
    n_hosp = len(hosp_map); band = args.band
    base_cols = build_feature_cols(df, args.target)
    extra = ["target_seasonal_baseline", "seasonal_expected_change"]
    theta_grid = np.arange(-2, band + 0.01, 0.5)
    rows = []

    for hz in args.horizons:
        label = horizon_label(hz)
        dfx = add_seasonal_delta(df, args.target, hz)
        print(f"\n===== Horizon +{label} =====")

        def run(name, fcols, loss_fn, calibrate):
            X, h, y, meta = make_sequences_by_hospital(dfx, args.target, fcols, args.lookback, hz)
            (Xtr, htr, ytr, mtr), (Xva, hva, yva, mva), (Xte, hte, yte, mte) = chronological_split(X, h, y, meta)
            nf = X.shape[-1]
            fs, ts, sx, sy, iy = make_scalers(Xtr, ytr, nf)
            m = train_gru(sx(Xtr), htr, sy(ytr), sx(Xva), hva, sy(yva), nf, n_hosp, device,
                          loss_fn, args.epochs, args.patience, args.batch_size)
            pva = iy(predict_model(m, sx(Xva), hva, device))
            pte = iy(predict_model(m, sx(Xte), hte, device))
            cur_va = mva["current_target_value"].astype(float).values
            cur_te = mte["current_target_value"].astype(float).values
            theta = best_theta(yva, pva, cur_va, band, theta_grid) if calibrate else band
            mt = metrics(yte, np.clip(pte, 0, None), cur_te, band, theta)
            mt.update({"horizon": label, "config": name, "theta": round(float(theta), 2), "n_feat": nf})
            rows.append(mt)
            print(f"  {name:26s} rise_rec={mt['rise_recall']:.3f} rise_prec={mt['rise_prec']:.3f} "
                  f"fall_rec={mt['fall_recall']:.3f} dir_acc={mt['dir_acc']:.3f} "
                  f"state_acc={mt['state_acc']:.3f} MAE={mt['mae']:.2f} (θ={theta:.1f})")

        run("base", base_cols, huber_loss, calibrate=False)
        run("+seasonal_delta", base_cols + extra, huber_loss, calibrate=False)
        run("+seasonal_delta+quantile", base_cols + extra, lambda p, t: pinball(p, t, args.tau), calibrate=True)

    out = pd.DataFrame(rows)
    out.to_csv(args.out, index=False)
    print(f"\nSaved {args.out}")
    print(out[["horizon", "config", "rise_recall", "rise_prec", "fall_recall", "dir_acc", "state_acc", "mae"]].to_string(index=False))


if __name__ == "__main__":
    main()
