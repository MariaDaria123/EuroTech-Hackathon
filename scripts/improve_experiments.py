#!/usr/bin/env python3
"""
FlowGuard accuracy experiments.

Fair head-to-head on identical chronological splits, judged on overall MAE,
overall pressure-state accuracy, AND transition-only metrics (rows where the
true state actually changes vs now). Candidates:

  - naive          : persistence (current value holds)
  - gru_abs        : current production GRU (loaded from checkpoint)
  - gru_delta      : GRU trained to predict the CHANGE from current value
  - hgb_abs        : HistGradientBoosting on the flattened window (absolute err)
  - hgb_delta      : HGB predicting the change from current value
  - ensemble       : mean(gru_abs, hgb_abs)

No new dependencies (HGB ships with scikit-learn).
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from sklearn.ensemble import HistGradientBoostingRegressor

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from train_ae_forecast_pipeline import (  # noqa: E402
    prepare_dataframe, build_feature_cols, make_sequences_by_hospital,
    chronological_split, SequenceRegressor, train_model, predict_model,
    horizon_label, STATE_THRESHOLDS,
)
from torch.utils.data import DataLoader, TensorDataset
from sklearn.preprocessing import StandardScaler


def st(v):
    return np.digitize(np.asarray(v, float), STATE_THRESHOLDS)


def metrics(name, actual, pred, current):
    cs, as_, ps = st(current), st(actual), st(pred)
    chg = as_ != cs
    mae = np.abs(actual - pred).mean()
    sacc = (ps == as_).mean()
    tacc = (ps[chg] == as_[chg]).mean() if chg.any() else float("nan")
    dirp = np.sign(pred[chg] - current[chg]); dira = np.sign(actual[chg] - current[chg])
    dacc = (dirp == dira).mean() if chg.any() else float("nan")
    tmae = np.abs(actual[chg] - pred[chg]).mean() if chg.any() else float("nan")
    return {"model": name, "MAE": round(mae, 3), "state_acc": round(sacc, 3),
            "trans_state_acc": round(float(tacc), 3), "trans_dir_acc": round(float(dacc), 3),
            "trans_MAE": round(float(tmae), 3)}


def train_gru(Xtr, htr, ytr, Xva, hva, yva, n_features, n_hosp, device, epochs, patience, bs):
    fs = StandardScaler().fit(Xtr.reshape(-1, n_features))
    ts = StandardScaler().fit(ytr.reshape(-1, 1))
    sx = lambda X: fs.transform(X.reshape(-1, n_features)).reshape(X.shape).astype(np.float32)
    sy = lambda y: ts.transform(y.reshape(-1, 1)).reshape(-1).astype(np.float32)
    tl = DataLoader(TensorDataset(torch.tensor(sx(Xtr)), torch.tensor(htr), torch.tensor(sy(ytr))), batch_size=bs, shuffle=True)
    vl = DataLoader(TensorDataset(torch.tensor(sx(Xva)), torch.tensor(hva), torch.tensor(sy(yva))), batch_size=bs)
    m = SequenceRegressor(n_features, n_hosp, "gru", hidden_size=64).to(device)
    train_model(m, tl, vl, epochs, patience, device)
    return m, fs, ts, sx


def gru_predict(m, fs, ts, sx, X, h, device):
    p = predict_model(m, sx(X), h, device)
    return ts.inverse_transform(p.reshape(-1, 1)).reshape(-1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="data/raw/ae_history_detailed.csv")
    ap.add_argument("--target", default="t3p95_minutes")
    ap.add_argument("--horizons", type=int, nargs="+", default=[4, 12])
    ap.add_argument("--lookback", type=int, default=8)
    ap.add_argument("--epochs", type=int, default=20)
    ap.add_argument("--patience", type=int, default=4)
    ap.add_argument("--batch-size", type=int, default=256)
    ap.add_argument("--models-dir", default="data/processed/ae_forecast_outputs")
    ap.add_argument("--out", default="data/processed/improve_experiments.csv")
    args = ap.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    df, hospital_to_id, _ = prepare_dataframe(args.csv, args.target)
    feature_cols = build_feature_cols(df, args.target)
    n_hosp = len(hospital_to_id)
    print(f"Data: {len(df)} grid rows, {n_hosp} hospitals, {len(feature_cols)} features")

    all_rows = []
    for hz in args.horizons:
        label = horizon_label(hz)
        print(f"\n===== Horizon +{label} =====")
        X, h, y, meta = make_sequences_by_hospital(df, args.target, feature_cols, args.lookback, hz)
        (Xtr, htr, ytr, mtr), (Xva, hva, yva, mva), (Xte, hte, yte, mte) = chronological_split(X, h, y, meta)
        nf = X.shape[-1]
        cur_tr = mtr["current_target_value"].astype(float).values
        cur_va = mva["current_target_value"].astype(float).values
        cur_te = mte["current_target_value"].astype(float).values
        rows = []

        # naive
        rows.append(metrics("naive", yte, cur_te, cur_te))

        # gru_abs from saved checkpoint (fall back to training if absent)
        ckpt = Path(args.models_dir) / label / "models" / "gru.pt"
        gru_abs_pred = None
        if ckpt.exists():
            ck = torch.load(ckpt, map_location=device, weights_only=False)
            m = SequenceRegressor(ck["n_cont_features"], ck["n_hospitals"], ck["model_type"], hidden_size=ck["hidden_size"]).to(device)
            m.load_state_dict(ck["model_state_dict"]); m.eval()
            fmean = np.array(ck["feature_scaler_mean"], np.float32); fscale = np.array(ck["feature_scaler_scale"], np.float32)
            sx = lambda X: ((X.reshape(-1, nf) - fmean) / fscale).reshape(X.shape).astype(np.float32)
            p = predict_model(m, sx(Xte), hte, device)
            gru_abs_pred = p * ck["target_scaler_scale"] + ck["target_scaler_mean"]
            rows.append(metrics("gru_abs(saved)", yte, gru_abs_pred, cur_te))
        else:
            print("  no saved gru.pt; training gru_abs")
            m, fs, ts, sx = train_gru(Xtr, htr, ytr, Xva, hva, yva, nf, n_hosp, device, args.epochs, args.patience, args.batch_size)
            gru_abs_pred = gru_predict(m, fs, ts, sx, Xte, hte, device)
            rows.append(metrics("gru_abs", yte, gru_abs_pred, cur_te))

        # gru_delta
        print("  training gru_delta...")
        m, fs, ts, sx = train_gru(Xtr, htr, ytr - cur_tr, Xva, hva, yva - cur_va, nf, n_hosp, device, args.epochs, args.patience, args.batch_size)
        gd = gru_predict(m, fs, ts, sx, Xte, hte, device) + cur_te
        rows.append(metrics("gru_delta", yte, gd, cur_te))

        # HGB on flattened window
        Ftr = Xtr.reshape(len(Xtr), -1); Fva = Xva.reshape(len(Xva), -1); Fte = Xte.reshape(len(Xte), -1)
        Ftr = np.column_stack([Ftr, htr]); Fva = np.column_stack([Fva, hva]); Fte = np.column_stack([Fte, hte])
        print("  training hgb_abs...")
        hgb = HistGradientBoostingRegressor(loss="absolute_error", max_iter=400, learning_rate=0.05,
                                            max_depth=None, l2_regularization=1.0, early_stopping=True,
                                            validation_fraction=0.1, random_state=42)
        hgb.fit(Ftr, ytr); hgb_abs_pred = hgb.predict(Fte)
        rows.append(metrics("hgb_abs", yte, hgb_abs_pred, cur_te))

        print("  training hgb_delta...")
        hgb2 = HistGradientBoostingRegressor(loss="absolute_error", max_iter=400, learning_rate=0.05,
                                             l2_regularization=1.0, early_stopping=True,
                                             validation_fraction=0.1, random_state=42)
        hgb2.fit(Ftr, ytr - cur_tr); hgb_delta_pred = hgb2.predict(Fte) + cur_te
        rows.append(metrics("hgb_delta", yte, hgb_delta_pred, cur_te))

        # ensemble
        ens = 0.5 * (gru_abs_pred + hgb_abs_pred)
        rows.append(metrics("ensemble(gru+hgb)", yte, ens, cur_te))
        ens2 = 0.5 * (gd + hgb_delta_pred)
        rows.append(metrics("ensemble_delta", yte, ens2, cur_te))

        rdf = pd.DataFrame(rows); rdf.insert(0, "horizon", label)
        print(rdf.to_string(index=False))
        all_rows.extend(rdf.to_dict("records"))

    out = pd.DataFrame(all_rows)
    out.to_csv(args.out, index=False)
    print(f"\nSaved {args.out}")


if __name__ == "__main__":
    main()
