#!/usr/bin/env python3
"""
FlowGuard boosted-tree forecasters.

Trains HistGradientBoostingRegressor models on the same normalized A&E frame,
same target, and same evaluation metrics as `train_forecast_models.py`, while
adding explicit short-term DELTA features for every wait-time channel.

Design choices:
- Same temporal preprocessing as the neural pipeline (regular 15-min grid,
  short-gap fill, horizon-specific seasonal features).
- Tree inputs are the LAST step of each valid sequence, because that row already
  contains the engineered lags/rollups that summarize recent history.
- Default objective is DELTA forecasting: predict the change from "now" to the
  horizon, then reconstruct the absolute forecast for MAE / state metrics.
- Exports overall metrics, per-hospital metrics, and row-level predictions with
  both absolute and delta outputs so we can audit accuracy by hospital and by
  direction of change.
"""

import argparse
import json
import pickle
from pathlib import Path
from typing import Dict, List, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error

from train_forecast_models import (
    STATE_LABELS,
    WAIT_COLUMNS,
    add_seasonal_delta,
    build_feature_cols as build_rnn_feature_cols,
    chronological_split,
    evaluate_predictions,
    horizon_label,
    make_sequences_by_hospital,
    plot_confusion,
    plot_pred_actual,
    prepare_dataframe,
    pressure_state,
    safe_name,
)


DEFAULT_HORIZONS = [4, 12]  # +1h, +3h
DEFAULT_OUTDIR = "data/processed/boosted_tree_outputs"
DIR_LABELS = ["fall", "no_change", "rise"]


def dir_class(delta: np.ndarray, band: float) -> np.ndarray:
    classes = np.ones(len(delta), dtype=int)
    classes[delta > band] = 2
    classes[delta < -band] = 0
    return classes


def add_wait_delta_features(
    df: pd.DataFrame,
    steps_to_labels: Tuple[Tuple[int, str], ...] = ((1, "15m"), (2, "30m")),
) -> pd.DataFrame:
    """Add short-horizon delta features for every wait column per hospital."""
    df = df.copy()
    for col in [c for c in WAIT_COLUMNS if c in df.columns]:
        grp = df.groupby("hospital", sort=False)[col]
        for steps, label in steps_to_labels:
            df[f"{col}_delta_{label}"] = grp.diff(steps)
    return df


def build_tree_feature_cols(df: pd.DataFrame, target: str) -> List[str]:
    cols = build_rnn_feature_cols(df, target)
    for col in [c for c in WAIT_COLUMNS if c in df.columns]:
        for label in ("15m", "30m"):
            delta_col = f"{col}_delta_{label}"
            if delta_col in df.columns:
                cols.append(delta_col)
    return cols


def tabularize_last_step(
    sequence_features: np.ndarray,
    hospital_ids: np.ndarray,
    hospital_to_id: Dict[str, int],
) -> Tuple[np.ndarray, List[str]]:
    """Convert (N, T, F) sequences into tabular rows using the final time step
    plus a one-hot hospital block. Trees then operate on a compact, explicit
    feature vector while still seeing the same engineered history summaries."""
    if len(sequence_features) == 0:
        return np.empty((0, 0), dtype=np.float32), []
    last_step = sequence_features[:, -1, :]
    num_hospitals = len(hospital_to_id)
    hospital_one_hot = np.eye(num_hospitals, dtype=np.float32)[hospital_ids]
    names_by_id = {idx: name for name, idx in hospital_to_id.items()}
    hospital_feature_names = [
        f"hospital__{safe_name(names_by_id[idx])}" for idx in range(num_hospitals)
    ]
    return np.concatenate([last_step, hospital_one_hot], axis=1), hospital_feature_names


def build_prediction_frame(
    meta: pd.DataFrame,
    actual: np.ndarray,
    predicted: np.ndarray,
    current: np.ndarray,
    band: float,
) -> pd.DataFrame:
    pred_df = meta.copy()
    pred_df["actual"] = actual
    pred_df["prediction"] = predicted
    pred_df["naive_prediction"] = current
    pred_df["actual_delta_minutes"] = actual - current
    pred_df["predicted_delta_minutes"] = predicted - current
    pred_df["naive_delta_minutes"] = 0.0
    pred_df["delta_error_minutes"] = pred_df["predicted_delta_minutes"] - pred_df["actual_delta_minutes"]
    pred_df["actual_state"] = [STATE_LABELS[i] for i in pressure_state(actual)]
    pred_df["predicted_state"] = [STATE_LABELS[i] for i in pressure_state(predicted)]
    pred_df["naive_state"] = [STATE_LABELS[i] for i in pressure_state(current)]

    actual_dir = dir_class(pred_df["actual_delta_minutes"].to_numpy(dtype=float), band)
    pred_dir = dir_class(pred_df["predicted_delta_minutes"].to_numpy(dtype=float), band)
    naive_dir = dir_class(pred_df["naive_delta_minutes"].to_numpy(dtype=float), band)
    pred_df["actual_direction"] = [DIR_LABELS[i] for i in actual_dir]
    pred_df["predicted_direction"] = [DIR_LABELS[i] for i in pred_dir]
    pred_df["naive_direction"] = [DIR_LABELS[i] for i in naive_dir]
    return pred_df


def direction_metrics(
    actual_delta: np.ndarray,
    predicted_delta: np.ndarray,
    band: float,
) -> Dict[str, float]:
    actual_dir = dir_class(actual_delta, band)
    predicted_dir = dir_class(predicted_delta, band)
    direction_accuracy = float((actual_dir == predicted_dir).mean()) if len(actual_dir) else float("nan")

    def recall_for(label: int) -> float:
        mask = actual_dir == label
        return float((predicted_dir[mask] == label).mean()) if mask.any() else float("nan")

    return {
        "direction_accuracy": round(direction_accuracy, 3),
        "rise_recall": round(recall_for(2), 3),
        "fall_recall": round(recall_for(0), 3),
        "nochange_recall": round(recall_for(1), 3),
    }


def compute_summary_metrics(
    actual: np.ndarray,
    predicted: np.ndarray,
    current: np.ndarray,
    band: float,
) -> Tuple[Dict[str, float], np.ndarray]:
    metrics, confusion = evaluate_predictions(actual, predicted, current)
    actual_delta = actual - current
    predicted_delta = predicted - current
    delta_metrics = {
        "delta_mae_minutes": round(float(mean_absolute_error(actual_delta, predicted_delta)), 3),
        "delta_rmse_minutes": round(float(mean_squared_error(actual_delta, predicted_delta) ** 0.5), 3),
    }
    metrics.update(delta_metrics)
    metrics.update(direction_metrics(actual_delta, predicted_delta, band))
    return metrics, confusion


def per_hospital_metrics(
    predictions: pd.DataFrame,
    band: float,
) -> pd.DataFrame:
    rows = []
    for hospital, group in predictions.groupby("hospital", sort=True):
        actual = group["actual"].to_numpy(dtype=float)
        predicted = group["prediction"].to_numpy(dtype=float)
        current = group["current_target_value"].to_numpy(dtype=float)
        metrics, _ = compute_summary_metrics(actual, predicted, current, band)
        rows.append({
            "hospital": hospital,
            "n_test": int(len(group)),
            **metrics,
        })
    return pd.DataFrame(rows).sort_values(["mae_minutes", "hospital"]).reset_index(drop=True)


def plot_per_hospital_mae(per_hospital_df: pd.DataFrame, out_path: Path) -> None:
    fig, ax = plt.subplots(figsize=(11, 6))
    plot_df = per_hospital_df.sort_values("mae_minutes")
    ax.barh(plot_df["hospital"], plot_df["mae_minutes"], color="#4477AA")
    ax.set_title("Per-hospital MAE")
    ax.set_xlabel("MAE minutes")
    fig.tight_layout()
    fig.savefig(out_path, dpi=160)
    plt.close(fig)


def train_hgb(
    X_train: np.ndarray,
    y_train: np.ndarray,
    args,
) -> HistGradientBoostingRegressor:
    model = HistGradientBoostingRegressor(
        loss="absolute_error",
        learning_rate=args.learning_rate,
        max_iter=args.max_iter,
        max_leaf_nodes=args.max_leaf_nodes,
        max_depth=args.max_depth,
        min_samples_leaf=args.min_samples_leaf,
        l2_regularization=args.l2_regularization,
        early_stopping=True,
        validation_fraction=args.internal_val_fraction,
        random_state=args.seed,
    )
    model.fit(X_train, y_train)
    return model


def run_horizon(
    df: pd.DataFrame,
    hospital_to_id: Dict[str, int],
    target: str,
    horizon: int,
    args,
    base_outdir: Path,
) -> Dict[str, float]:
    label = horizon_label(horizon)
    outdir = base_outdir / label
    plots_dir = outdir / "plots"
    model_dir = outdir / "models"
    for directory in (outdir, plots_dir, model_dir):
        directory.mkdir(parents=True, exist_ok=True)

    dfh = add_wait_delta_features(add_seasonal_delta(df, target, horizon))
    feature_cols = build_tree_feature_cols(dfh, target)
    X_seq, hosp, y, meta = make_sequences_by_hospital(dfh, target, feature_cols, args.lookback, horizon)
    if len(X_seq) < 100:
        print(f"Skipping +{label}: only {len(X_seq)} valid sequences.")
        return {}

    X_tab, hospital_feature_names = tabularize_last_step(X_seq, hosp, hospital_to_id)
    feature_names = feature_cols + hospital_feature_names
    splits = chronological_split(X_tab, hosp, y, meta, train_frac=args.train_frac, val_frac=args.val_frac)
    (Xtr, htr, ytr, mtr), (Xva, hva, yva, mva), (Xte, hte, yte, mte) = splits

    current_tr = mtr["current_target_value"].astype(float).to_numpy()
    current_va = mva["current_target_value"].astype(float).to_numpy()
    current_te = mte["current_target_value"].astype(float).to_numpy()
    ytr_delta = ytr - current_tr if args.target_mode == "delta" else ytr
    yva_delta = yva - current_va if args.target_mode == "delta" else yva

    print(
        f"\n=== Boosted tree +{label} | rows train/val/test = "
        f"{len(Xtr)}/{len(Xva)}/{len(Xte)} | features={len(feature_names)} | "
        f"target_mode={args.target_mode}"
    )

    model = train_hgb(Xtr, ytr_delta, args)
    val_pred_core = model.predict(Xva)
    test_pred_core = model.predict(Xte)
    val_pred = val_pred_core + current_va if args.target_mode == "delta" else val_pred_core
    test_pred = test_pred_core + current_te if args.target_mode == "delta" else test_pred_core
    val_pred = np.clip(val_pred, 0.0, None)
    test_pred = np.clip(test_pred, 0.0, None)
    val_residual_std = float(np.std(yva - val_pred)) if len(yva) else 0.0

    metrics, confusion = compute_summary_metrics(yte, test_pred, current_te, args.delta_band)
    prediction_df = build_prediction_frame(mte, yte, test_pred, current_te, args.delta_band)
    per_hospital_df = per_hospital_metrics(prediction_df, args.delta_band)

    metrics_row = {
        "horizon": label,
        "model": "hist_gradient_boosting",
        "scope": "global_tabular",
        "target_mode": args.target_mode,
        "rows_train": int(len(Xtr)),
        "rows_val": int(len(Xva)),
        "rows_test": int(len(Xte)),
        "n_features": int(len(feature_names)),
        "val_residual_std": round(val_residual_std, 3),
        **metrics,
    }

    checkpoint = {
        "model": model,
        "feature_names": feature_names,
        "base_feature_cols": feature_cols,
        "hospital_to_id": hospital_to_id,
        "target": target,
        "target_mode": args.target_mode,
        "lookback": args.lookback,
        "horizon": horizon,
        "horizon_label": label,
        "delta_band": args.delta_band,
        "val_residual_std": val_residual_std,
        "metrics": metrics_row,
    }
    with open(model_dir / "hist_gradient_boosting.pkl", "wb") as handle:
        pickle.dump(checkpoint, handle)

    with open(outdir / "model_metadata.json", "w", encoding="utf-8") as handle:
        json.dump(
            {
                "feature_names": feature_names,
                "base_feature_cols": feature_cols,
                "delta_feature_cols": [c for c in feature_cols if "_delta_" in c],
                "target_mode": args.target_mode,
                "val_residual_std": val_residual_std,
                "metrics": metrics_row,
            },
            handle,
            indent=2,
        )

    pd.DataFrame([metrics_row]).to_csv(outdir / "model_metrics.csv", index=False)
    with open(outdir / "model_metrics.json", "w", encoding="utf-8") as handle:
        json.dump([metrics_row], handle, indent=2)

    prediction_df.to_csv(outdir / "test_predictions.csv", index=False)
    per_hospital_df.to_csv(outdir / "per_hospital_metrics.csv", index=False)
    with open(outdir / "per_hospital_metrics.json", "w", encoding="utf-8") as handle:
        json.dump(per_hospital_df.to_dict("records"), handle, indent=2)

    plot_pred_actual(
        yte,
        test_pred,
        mte,
        f"HGB +{label} pred vs actual ({target})",
        plots_dir / "pred_vs_actual.png",
    )
    plot_confusion(
        confusion,
        STATE_LABELS,
        f"HGB +{label} state confusion",
        plots_dir / "confusion.png",
    )
    plot_per_hospital_mae(per_hospital_df, plots_dir / "per_hospital_mae.png")

    print(
        f"  overall MAE {metrics_row['mae_minutes']} vs naive {metrics_row['naive_mae_minutes']} "
        f"({metrics_row['mae_improvement_pct']:+.1f}%), delta MAE {metrics_row['delta_mae_minutes']}, "
        f"state acc {metrics_row['state_accuracy']}, direction acc {metrics_row['direction_accuracy']}"
    )
    print("  best hospitals by MAE:")
    print(per_hospital_df.head(5)[["hospital", "mae_minutes", "direction_accuracy"]].to_string(index=False))
    print("  worst hospitals by MAE:")
    print(per_hospital_df.tail(5)[["hospital", "mae_minutes", "direction_accuracy"]].to_string(index=False))

    return metrics_row


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Train FlowGuard boosted-tree forecasters.")
    parser.add_argument("--csv", default="data/raw/ae_history_detailed.csv")
    parser.add_argument("--target", default="t3p95_minutes")
    parser.add_argument("--lookback", type=int, default=8)
    parser.add_argument("--horizons", type=int, nargs="+", default=DEFAULT_HORIZONS)
    parser.add_argument("--outdir", default=DEFAULT_OUTDIR)
    parser.add_argument("--target-mode", choices=["delta", "absolute"], default="delta")
    parser.add_argument("--delta-band", type=float, default=5.0,
                        help="No-change band for direction metrics: |delta| <= band.")
    parser.add_argument("--train-frac", type=float, default=0.7)
    parser.add_argument("--val-frac", type=float, default=0.15)
    parser.add_argument("--max-iter", type=int, default=500)
    parser.add_argument("--learning-rate", type=float, default=0.05)
    parser.add_argument("--max-leaf-nodes", type=int, default=31)
    parser.add_argument("--max-depth", type=int, default=None)
    parser.add_argument("--min-samples-leaf", type=int, default=20)
    parser.add_argument("--l2-regularization", type=float, default=1.0)
    parser.add_argument("--internal-val-fraction", type=float, default=0.1)
    parser.add_argument("--seed", type=int, default=42)
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    base_outdir = Path(args.outdir)
    base_outdir.mkdir(parents=True, exist_ok=True)

    df, hospital_to_id, grid_stats = prepare_dataframe(args.csv, args.target)
    print(
        f"Loaded {grid_stats['raw_rows']} raw rows -> {grid_stats['grid_rows']} grid rows "
        f"({grid_stats['valid_grid_rows']} valid) across {len(hospital_to_id)} hospitals."
    )

    summary_rows = []
    for horizon in args.horizons:
        row = run_horizon(df, hospital_to_id, args.target, horizon, args, base_outdir)
        if row:
            summary_rows.append(row)

    if summary_rows:
        summary_df = pd.DataFrame(summary_rows).sort_values(["horizon", "mae_minutes"])
        summary_df.to_csv(base_outdir / "all_horizons_metrics.csv", index=False)
        with open(base_outdir / "all_horizons_metrics.json", "w", encoding="utf-8") as handle:
            json.dump(summary_rows, handle, indent=2)
        print("\n=== Boosted tree summary ===")
        print(
            summary_df[
                [
                    "horizon",
                    "mae_minutes",
                    "naive_mae_minutes",
                    "mae_improvement_pct",
                    "delta_mae_minutes",
                    "state_accuracy",
                    "direction_accuracy",
                ]
            ].to_string(index=False)
        )
    print(f"\nSaved outputs to {base_outdir.resolve()}")


if __name__ == "__main__":
    main()
