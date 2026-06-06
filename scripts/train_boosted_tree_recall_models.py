#!/usr/bin/env python3
"""
FlowGuard recall-focused boosted-tree forecasters.

This variant keeps the same preprocessing and exported artifacts as the base
boosted-tree model, but changes the objective to focus more on change events:

- first predict direction class: fall / no_change / rise
- then predict the magnitude of the rise or fall
- reconstruct the final forecasted absolute wait time

The direction classifier is trained with asymmetric sample weights so rise and
fall events matter more than no-change rows. At prediction time, rise/fall class
probabilities can be tilted further to lift recall on worsening / easing cases.

Outputs mirror `train_boosted_tree_models.py`, but live under a separate folder
by default so this model never overwrites the archived delta regressor.
"""

import argparse
import json
import pickle
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

from train_boosted_tree_models import (
    DEFAULT_HORIZONS,
    DIR_LABELS,
    add_wait_delta_features,
    build_prediction_frame,
    build_tree_feature_cols,
    compute_summary_metrics,
    per_hospital_metrics,
    plot_per_hospital_mae,
    tabularize_last_step,
)
from train_forecast_models import (
    STATE_LABELS,
    add_seasonal_delta,
    build_feature_cols as build_rnn_feature_cols,
    chronological_split,
    horizon_label,
    make_sequences_by_hospital,
    plot_confusion,
    plot_pred_actual,
    prepare_dataframe,
)


DEFAULT_OUTDIR = "data/processed/boosted_tree_recall_outputs"


def direction_class(delta: np.ndarray, band: float) -> np.ndarray:
    classes = np.ones(len(delta), dtype=np.int64)
    classes[delta > band] = 2
    classes[delta < -band] = 0
    return classes


def build_direction_weights(
    classes: np.ndarray,
    rise_weight: float,
    fall_weight: float,
    nochange_weight: float,
) -> np.ndarray:
    weights = np.full(len(classes), nochange_weight, dtype=np.float32)
    weights[classes == 2] = rise_weight
    weights[classes == 0] = fall_weight
    return weights


def fit_direction_classifier(
    X_train: np.ndarray,
    direction_train: np.ndarray,
    sample_weights: np.ndarray,
    args,
) -> HistGradientBoostingClassifier:
    model = HistGradientBoostingClassifier(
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
    model.fit(X_train, direction_train, sample_weight=sample_weights)
    return model


def fit_magnitude_regressor(
    X_train: np.ndarray,
    y_train: np.ndarray,
    sample_weight: np.ndarray,
    args,
) -> HistGradientBoostingRegressor | None:
    if len(X_train) < args.min_examples_per_change_model:
        return None
    model = HistGradientBoostingRegressor(
        loss="absolute_error",
        learning_rate=args.learning_rate,
        max_iter=args.max_iter,
        max_leaf_nodes=args.max_leaf_nodes,
        max_depth=args.max_depth,
        min_samples_leaf=max(5, args.min_samples_leaf // 2),
        l2_regularization=args.l2_regularization,
        early_stopping=True,
        validation_fraction=args.internal_val_fraction,
        random_state=args.seed,
    )
    model.fit(X_train, y_train, sample_weight=sample_weight)
    return model


def adjust_direction_probabilities(
    probabilities: np.ndarray,
    rise_boost: float,
    fall_boost: float,
) -> np.ndarray:
    adjusted = probabilities.copy()
    adjusted[:, 2] *= rise_boost
    adjusted[:, 0] *= fall_boost
    denom = adjusted.sum(axis=1, keepdims=True)
    denom[denom == 0] = 1.0
    return adjusted / denom


def predict_directional_delta(
    classifier: HistGradientBoostingClassifier,
    rise_regressor: HistGradientBoostingRegressor | None,
    fall_regressor: HistGradientBoostingRegressor | None,
    X: np.ndarray,
    args,
) -> tuple[np.ndarray, np.ndarray]:
    probabilities = classifier.predict_proba(X)
    probabilities = adjust_direction_probabilities(
        probabilities,
        rise_boost=args.rise_decision_boost,
        fall_boost=args.fall_decision_boost,
    )
    classes = probabilities.argmax(axis=1)

    predicted_delta = np.zeros(len(X), dtype=np.float32)
    rise_mask = classes == 2
    fall_mask = classes == 0

    if rise_mask.any():
        if rise_regressor is not None:
            rise_delta = rise_regressor.predict(X[rise_mask])
        else:
            rise_delta = np.full(rise_mask.sum(), args.delta_band, dtype=np.float32)
        predicted_delta[rise_mask] = np.maximum(args.delta_band, rise_delta)

    if fall_mask.any():
        if fall_regressor is not None:
            fall_delta = fall_regressor.predict(X[fall_mask])
        else:
            fall_delta = np.full(fall_mask.sum(), args.delta_band, dtype=np.float32)
        predicted_delta[fall_mask] = -np.maximum(args.delta_band, fall_delta)

    return predicted_delta, classes


def safe_average(values: pd.Series) -> float:
    usable = values.dropna()
    return float(usable.mean()) if len(usable) else float("nan")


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
    (Xtr, _, ytr, mtr), (Xva, _, yva, mva), (Xte, _, yte, mte) = splits

    current_tr = mtr["current_target_value"].astype(float).to_numpy()
    current_va = mva["current_target_value"].astype(float).to_numpy()
    current_te = mte["current_target_value"].astype(float).to_numpy()
    delta_tr = ytr - current_tr
    delta_va = yva - current_va

    direction_tr = direction_class(delta_tr, args.delta_band)
    sample_weights = build_direction_weights(
        direction_tr,
        rise_weight=args.rise_weight,
        fall_weight=args.fall_weight,
        nochange_weight=args.nochange_weight,
    )

    print(
        f"\n=== Recall-focused boosted tree +{label} | rows train/val/test = "
        f"{len(Xtr)}/{len(Xva)}/{len(Xte)} | features={len(feature_names)}"
    )

    classifier = fit_direction_classifier(Xtr, direction_tr, sample_weights, args)
    rise_mask = delta_tr > args.delta_band
    fall_mask = delta_tr < -args.delta_band
    rise_regressor = fit_magnitude_regressor(
        Xtr[rise_mask],
        delta_tr[rise_mask],
        np.full(rise_mask.sum(), args.rise_weight, dtype=np.float32),
        args,
    )
    fall_regressor = fit_magnitude_regressor(
        Xtr[fall_mask],
        -delta_tr[fall_mask],
        np.full(fall_mask.sum(), args.fall_weight, dtype=np.float32),
        args,
    )

    val_delta_pred, _ = predict_directional_delta(classifier, rise_regressor, fall_regressor, Xva, args)
    test_delta_pred, predicted_classes = predict_directional_delta(classifier, rise_regressor, fall_regressor, Xte, args)
    val_pred = np.clip(current_va + val_delta_pred, 0.0, None)
    test_pred = np.clip(current_te + test_delta_pred, 0.0, None)
    val_residual_std = float(np.std(yva - val_pred)) if len(yva) else 0.0

    metrics, confusion = compute_summary_metrics(yte, test_pred, current_te, args.delta_band)
    prediction_df = build_prediction_frame(mte, yte, test_pred, current_te, args.delta_band)
    prediction_df["predicted_direction_from_classifier"] = [DIR_LABELS[i] for i in predicted_classes]
    per_hospital_df = per_hospital_metrics(prediction_df, args.delta_band)

    metrics_row = {
        "horizon": label,
        "model": "hist_gradient_boosting_directional",
        "scope": "global_tabular_directional",
        "target_mode": "directional_delta",
        "rows_train": int(len(Xtr)),
        "rows_val": int(len(Xva)),
        "rows_test": int(len(Xte)),
        "n_features": int(len(feature_names)),
        "val_residual_std": round(val_residual_std, 3),
        "rise_weight": args.rise_weight,
        "fall_weight": args.fall_weight,
        "nochange_weight": args.nochange_weight,
        "rise_decision_boost": args.rise_decision_boost,
        "fall_decision_boost": args.fall_decision_boost,
        **metrics,
    }

    checkpoint = {
        "direction_classifier": classifier,
        "rise_regressor": rise_regressor,
        "fall_regressor": fall_regressor,
        "feature_names": feature_names,
        "base_feature_cols": feature_cols,
        "hospital_to_id": hospital_to_id,
        "target": target,
        "target_mode": "directional_delta",
        "lookback": args.lookback,
        "horizon": horizon,
        "horizon_label": label,
        "delta_band": args.delta_band,
        "rise_weight": args.rise_weight,
        "fall_weight": args.fall_weight,
        "nochange_weight": args.nochange_weight,
        "rise_decision_boost": args.rise_decision_boost,
        "fall_decision_boost": args.fall_decision_boost,
        "val_residual_std": val_residual_std,
        "metrics": metrics_row,
    }
    with open(model_dir / "hist_gradient_boosting_directional.pkl", "wb") as handle:
        pickle.dump(checkpoint, handle)

    with open(outdir / "model_metadata.json", "w", encoding="utf-8") as handle:
        json.dump(
            {
                "feature_names": feature_names,
                "base_feature_cols": feature_cols,
                "delta_feature_cols": [c for c in feature_cols if "_delta_" in c],
                "target_mode": "directional_delta",
                "rise_weight": args.rise_weight,
                "fall_weight": args.fall_weight,
                "nochange_weight": args.nochange_weight,
                "rise_decision_boost": args.rise_decision_boost,
                "fall_decision_boost": args.fall_decision_boost,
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
        f"Directional HGB +{label} pred vs actual ({target})",
        plots_dir / "pred_vs_actual.png",
    )
    plot_confusion(
        confusion,
        STATE_LABELS,
        f"Directional HGB +{label} state confusion",
        plots_dir / "confusion.png",
    )
    plot_per_hospital_mae(per_hospital_df, plots_dir / "per_hospital_mae.png")

    print(
        f"  overall MAE {metrics_row['mae_minutes']} vs naive {metrics_row['naive_mae_minutes']} "
        f"({metrics_row['mae_improvement_pct']:+.1f}%), rise recall {metrics_row['rise_recall']}, "
        f"fall recall {metrics_row['fall_recall']}, direction acc {metrics_row['direction_accuracy']}"
    )
    print("  best hospitals by rise recall:")
    print(per_hospital_df.sort_values(["rise_recall", "mae_minutes"], ascending=[False, True]).head(5)[["hospital", "rise_recall", "fall_recall", "mae_minutes"]].to_string(index=False))
    print("  weakest hospitals by rise recall:")
    print(per_hospital_df.sort_values(["rise_recall", "mae_minutes"], ascending=[True, False]).head(5)[["hospital", "rise_recall", "fall_recall", "mae_minutes"]].to_string(index=False))

    return metrics_row


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Train FlowGuard recall-focused boosted-tree forecasters.")
    parser.add_argument("--csv", default="data/raw/ae_history_detailed.csv")
    parser.add_argument("--target", default="t3p95_minutes")
    parser.add_argument("--lookback", type=int, default=8)
    parser.add_argument("--horizons", type=int, nargs="+", default=DEFAULT_HORIZONS)
    parser.add_argument("--outdir", default=DEFAULT_OUTDIR)
    parser.add_argument("--delta-band", type=float, default=5.0)
    parser.add_argument("--train-frac", type=float, default=0.7)
    parser.add_argument("--val-frac", type=float, default=0.15)
    parser.add_argument("--max-iter", type=int, default=500)
    parser.add_argument("--learning-rate", type=float, default=0.05)
    parser.add_argument("--max-leaf-nodes", type=int, default=31)
    parser.add_argument("--max-depth", type=int, default=None)
    parser.add_argument("--min-samples-leaf", type=int, default=20)
    parser.add_argument("--l2-regularization", type=float, default=1.0)
    parser.add_argument("--internal-val-fraction", type=float, default=0.1)
    parser.add_argument("--min-examples-per-change-model", type=int, default=50)
    parser.add_argument("--rise-weight", type=float, default=3.0)
    parser.add_argument("--fall-weight", type=float, default=2.0)
    parser.add_argument("--nochange-weight", type=float, default=1.0)
    parser.add_argument("--rise-decision-boost", type=float, default=1.25)
    parser.add_argument("--fall-decision-boost", type=float, default=1.1)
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
        print("\n=== Recall-focused boosted tree summary ===")
        print(
            summary_df[
                [
                    "horizon",
                    "mae_minutes",
                    "naive_mae_minutes",
                    "mae_improvement_pct",
                    "direction_accuracy",
                    "rise_recall",
                    "fall_recall",
                ]
            ].to_string(index=False)
        )
    print(f"\nSaved outputs to {base_outdir.resolve()}")


if __name__ == "__main__":
    main()
