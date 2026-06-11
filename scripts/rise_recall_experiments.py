#!/usr/bin/env python3
"""
FlowGuard rise-recall experiments.

The production GRU under-predicts surges (symmetric loss -> regression to the
mean), so a real rise often lands inside the no-change band and is missed. This
script measures fixes that lean the model UP on rises, reporting rise recall AND
precision (boosting recall trivially by crying "rise" everywhere is not a win).

Candidates (global model, per horizon):
  - baseline            : current Huber GRU (loaded), rise if Δ̂ > band
  - baseline+thresh     : same model, rise threshold θ calibrated on validation
  - asym_huber          : GRU trained penalising UNDER-prediction (alpha x)
  - quantile_0.7        : GRU trained with pinball loss at τ=0.7 (predicts higher)
  - asym+thresh / quant+thresh : above with calibrated rise threshold

A "rise" = actual increases by more than `band` minutes over the horizon.
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset
from sklearn.preprocessing import StandardScaler

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from train_forecast_models import (  # noqa: E402
    prepare_dataframe, build_feature_cols, make_sequences_by_hospital,
    chronological_split, SequenceRegressor, predict_model, pressure_state,
    horizon_label,
)


def make_scalers(Xtr, ytr, nf):
    fs = StandardScaler().fit(Xtr.reshape(-1, nf))
    ts = StandardScaler().fit(ytr.reshape(-1, 1))
    sx = lambda X: fs.transform(X.reshape(-1, nf)).reshape(X.shape).astype(np.float32)
    sy = lambda y: ts.transform(y.reshape(-1, 1)).reshape(-1).astype(np.float32)
    iy = lambda y: ts.inverse_transform(y.reshape(-1, 1)).reshape(-1)
    return fs, ts, sx, sy, iy


def asym_huber(pred, target, alpha, beta=1.0):
    # penalise under-prediction (pred < target) by `alpha`
    err = pred - target
    w = torch.where(err < 0, torch.as_tensor(alpha, device=pred.device), torch.as_tensor(1.0, device=pred.device))
    absd = err.abs()
    quad = 0.5 * (absd ** 2) / beta
    lin = absd - 0.5 * beta
    huber = torch.where(absd < beta, quad, lin)
    return (w * huber).mean()


def pinball(pred, target, tau):
    err = target - pred
    return torch.maximum(tau * err, (tau - 1) * err).mean()


def train_gru(Xtr, htr, ytr_s, Xva, hva, yva_s, nf, n_hosp, device, loss_fn, epochs, patience, bs):
    tl = DataLoader(TensorDataset(torch.tensor(Xtr), torch.tensor(htr), torch.tensor(ytr_s)), batch_size=bs, shuffle=True)
    vl = DataLoader(TensorDataset(torch.tensor(Xva), torch.tensor(hva), torch.tensor(yva_s)), batch_size=bs)
    m = SequenceRegressor(nf, n_hosp, "gru", hidden_size=64).to(device)
    opt = torch.optim.AdamW(m.parameters(), lr=1e-3, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.ReduceLROnPlateau(opt, factor=0.5, patience=2)
    best, best_state, bad = 1e9, None, 0
    for ep in range(epochs):
        m.train()
        for xb, hb, yb in tl:
            xb, hb, yb = xb.to(device), hb.to(device), yb.to(device)
            opt.zero_grad(); loss = loss_fn(m(xb, hb), yb); loss.backward()
            nn.utils.clip_grad_norm_(m.parameters(), 1.0); opt.step()
        m.eval(); vs = []
        with torch.no_grad():
            for xb, hb, yb in vl:
                vs.append(loss_fn(m(xb.to(device), hb.to(device)), yb.to(device)).item())
        v = float(np.mean(vs)); sched.step(v)
        if v < best - 1e-6:
            best, best_state, bad = v, {k: t.detach().cpu().clone() for k, t in m.state_dict().items()}, 0
        else:
            bad += 1
            if bad >= patience:
                break
    if best_state:
        m.load_state_dict(best_state)
    return m


def rise_metrics(actual, pred, cur, band, theta):
    a_rise = (actual - cur) > band
    p_rise = (pred - cur) > theta
    tp = int((a_rise & p_rise).sum()); fp = int((~a_rise & p_rise).sum()); fn = int((a_rise & ~p_rise).sum())
    rec = tp / (tp + fn) if (tp + fn) else float("nan")
    prec = tp / (tp + fp) if (tp + fp) else float("nan")
    f1 = 2 * rec * prec / (rec + prec) if rec and prec and (rec + prec) else 0.0
    # 3-class direction accuracy (rise via theta, fall via -band)
    da = np.where(actual - cur > band, 2, np.where(actual - cur < -band, 0, 1))
    dp = np.where(pred - cur > theta, 2, np.where(pred - cur < -band, 0, 1))
    return {"rise_recall": round(rec, 3), "rise_precision": round(prec, 3), "rise_f1": round(f1, 3),
            "dir_acc": round(float((da == dp).mean()), 3),
            "mae": round(float(np.abs(actual - pred).mean()), 3)}


def best_theta(actual, pred, cur, band, grid):
    # maximise rise F1 on validation
    best_t, best_f1 = band, -1
    for t in grid:
        m = rise_metrics(actual, pred, cur, band, t)
        if m["rise_f1"] > best_f1:
            best_f1, best_t = m["rise_f1"], t
    return best_t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="data/raw/ae_history_detailed.csv")
    ap.add_argument("--target", default="t3p95_minutes")
    ap.add_argument("--horizons", type=int, nargs="+", default=[4, 12])
    ap.add_argument("--lookback", type=int, default=8)
    ap.add_argument("--band", type=float, default=5.0)
    ap.add_argument("--alpha", type=float, default=3.0, help="under-prediction penalty for asym_huber")
    ap.add_argument("--tau", type=float, default=0.7)
    ap.add_argument("--epochs", type=int, default=18)
    ap.add_argument("--patience", type=int, default=4)
    ap.add_argument("--batch-size", type=int, default=256)
    ap.add_argument("--models-dir", default="data/processed/ae_forecast_outputs")
    ap.add_argument("--out", default="data/processed/rise_recall_experiments.csv")
    args = ap.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    df, hosp_map, _ = prepare_dataframe(args.csv, args.target)
    fcols = build_feature_cols(df, args.target)
    nf = len(fcols); n_hosp = len(hosp_map); band = args.band
    theta_grid = np.arange(-2, band + 0.01, 0.5)
    rows = []

    for hz in args.horizons:
        label = horizon_label(hz)
        print(f"\n===== Horizon +{label} (band ±{band:.0f}, alpha={args.alpha}, tau={args.tau}) =====")
        X, h, y, meta = make_sequences_by_hospital(df, args.target, fcols, args.lookback, hz)
        (Xtr, htr, ytr, mtr), (Xva, hva, yva, mva), (Xte, hte, yte, mte) = chronological_split(X, h, y, meta)
        fs, ts, sx, sy, iy = make_scalers(Xtr, ytr, nf)
        Xtr_s, Xva_s, Xte_s = sx(Xtr), sx(Xva), sx(Xte)
        cur_va = mva["current_target_value"].astype(float).values
        cur_te = mte["current_target_value"].astype(float).values

        def evaluate(name, model_pred_va, model_pred_te, calibrate):
            theta = best_theta(yva, model_pred_va, cur_va, band, theta_grid) if calibrate else band
            m = rise_metrics(yte, model_pred_te, cur_te, band, theta)
            m.update({"horizon": label, "candidate": name, "theta": round(float(theta), 2)})
            rows.append(m)
            print(f"  {name:18s} θ={theta:>4.1f}  rise_recall={m['rise_recall']:.3f}  "
                  f"rise_prec={m['rise_precision']:.3f}  rise_f1={m['rise_f1']:.3f}  "
                  f"dir_acc={m['dir_acc']:.3f}  MAE={m['mae']:.2f}")

        # baseline: load saved global gru
        ckpt = Path(args.models_dir) / label / "models" / "gru.pt"
        ck = torch.load(ckpt, map_location=device, weights_only=False)
        bm = SequenceRegressor(ck["n_cont_features"], ck["n_hospitals"], ck["model_type"], hidden_size=ck["hidden_size"]).to(device)
        bm.load_state_dict(ck["model_state_dict"]); bm.eval()
        fmean = np.array(ck["feature_scaler_mean"], np.float32); fscale = np.array(ck["feature_scaler_scale"], np.float32)
        bx = lambda X: ((X.reshape(-1, nf) - fmean) / fscale).reshape(X.shape).astype(np.float32)
        b_va = predict_model(bm, bx(Xva), hva, device) * ck["target_scaler_scale"] + ck["target_scaler_mean"]
        b_te = predict_model(bm, bx(Xte), hte, device) * ck["target_scaler_scale"] + ck["target_scaler_mean"]
        evaluate("baseline", b_va, b_te, calibrate=False)
        evaluate("baseline+thresh", b_va, b_te, calibrate=True)

        # asym huber
        print("  training asym_huber...")
        am = train_gru(Xtr_s, htr, sy(ytr), Xva_s, hva, sy(yva), nf, n_hosp, device,
                       lambda p, t: asym_huber(p, t, args.alpha), args.epochs, args.patience, args.batch_size)
        a_va = iy(predict_model(am, Xva_s, hva, device)); a_te = iy(predict_model(am, Xte_s, hte, device))
        evaluate("asym_huber", a_va, a_te, calibrate=False)
        evaluate("asym+thresh", a_va, a_te, calibrate=True)

        # quantile
        print("  training quantile_0.7...")
        qm = train_gru(Xtr_s, htr, sy(ytr), Xva_s, hva, sy(yva), nf, n_hosp, device,
                       lambda p, t: pinball(p, t, args.tau), args.epochs, args.patience, args.batch_size)
        q_va = iy(predict_model(qm, Xva_s, hva, device)); q_te = iy(predict_model(qm, Xte_s, hte, device))
        evaluate(f"quantile_{args.tau}", q_va, q_te, calibrate=False)
        evaluate(f"quant+thresh", q_va, q_te, calibrate=True)

    out = pd.DataFrame(rows)
    out.to_csv(args.out, index=False)
    print(f"\nSaved {args.out}")


if __name__ == "__main__":
    main()
