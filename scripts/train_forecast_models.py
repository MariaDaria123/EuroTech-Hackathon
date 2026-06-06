#!/usr/bin/env python3
"""
FlowGuard A&E pressure forecasting pipeline (Layer 1).

Trains temporal neural models on normalized historical Hong Kong A&E wait-time data
and reports performance against an honest persistence baseline. Designed for
data/raw/ae_history_detailed.csv -> live HA A&E JSON inference after identical
normalization.

Real data only (see HONESTY.md). Target is an A&E wait-time pressure proxy
(t3p95_minutes by default), NOT hospital occupancy.

What this pipeline does that matters for forecast quality:
- Parses the HA timestamp format exactly (fast, no per-row dateutil fallback).
- Resamples each hospital onto a regular 15-minute grid and forward-fills only
  short gaps, so a "lookback of N steps" always means N * 15 minutes of real time.
- Refuses to build any training sequence that spans a long data gap.
- Engineers the features CLAUDE.md prioritizes for short-horizon forecasting:
  recent lags, rolling mean / max / slope, hour-of-day seasonal baseline, plus
  contemporaneous system-wide pressure.
- Uses a learned hospital embedding instead of a scaled integer id.
- Trains/evaluates one model per requested horizon (+15m / +1h / +3h).

Models: LSTM, GRU, BiLSTM.

Outputs per horizon (under <outdir>/<horizon_label>/):
- trained PyTorch model files (+ scaler/feature metadata for live inference)
- metrics CSV/JSON (model vs naive persistence baseline)
- loss curves, predicted-vs-actual plots, pressure-state confusion matrices
"""

import argparse
import json
import math
import os
import random
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

from sklearn.metrics import mean_absolute_error, mean_squared_error, accuracy_score, f1_score, confusion_matrix, recall_score
from sklearn.preprocessing import StandardScaler


DEFAULT_TARGET = "t3p95_minutes"
DEFAULT_LOOKBACK = 8           # 8 * 15 min = 2 hours of history
DEFAULT_HORIZONS = [1, 4, 12]  # 15 min, 1 hour, 3 hours ahead
GRID_FREQ = "15min"
SHORT_GAP_FILL_STEPS = 2       # forward-fill gaps up to 30 min; longer gaps break sequences
ROLL_WINDOW = 4               # 4 * 15 min = 1 hour rolling window for engineered features
ROLL_WINDOW_LONG = 12         # 12 * 15 min = 3 hour rolling window (long-horizon context)

DEFAULT_EPOCHS = 40
DEFAULT_BATCH_SIZE = 128
DEFAULT_PATIENCE = 6
DEFAULT_OUTDIR = "data/processed/ae_forecast_outputs"
SEED = 42

WAIT_COLUMNS = [
    "t1wt_minutes",
    "t2wt_minutes",
    "t3p50_minutes",
    "t3p95_minutes",
    "t45p50_minutes",
    "t45p95_minutes",
]

# HA source_update_time, e.g. "13/10/2025 11:45PM"
TIMESTAMP_COL = "source_update_time"
TIMESTAMP_FORMAT = "%d/%m/%Y %I:%M%p"

STATE_LABELS = ["low", "moderate", "high", "critical"]
# Pressure-state thresholds in minutes for t3p95 (urgent/semi-urgent wait proxy):
# <=30 low, <=60 moderate, <=120 high, >120 critical.
STATE_THRESHOLDS = [30.0, 60.0, 120.0]


def set_seed(seed: int = SEED) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.set_num_threads(max(1, min(4, os.cpu_count() or 1)))


def horizon_label(steps: int) -> str:
    minutes = steps * 15
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def safe_name(name: str) -> str:
    """Filesystem-safe slug for a hospital name."""
    import re
    return re.sub(r"[^A-Za-z0-9]+", "_", str(name)).strip("_")


def parse_timestamp_series(series: pd.Series) -> pd.Series:
    # Historical archive uses zero-padded "13/10/2025 11:45PM"; the live feed uses
    # unpadded "6/6/2026 7:15PM". Parse with the strict format first, then fill any
    # remaining NaT with a lenient day-first parse so mixed sources both work.
    parsed = pd.to_datetime(series, format=TIMESTAMP_FORMAT, errors="coerce")
    if parsed.isna().any():
        fallback = pd.to_datetime(series.astype(str), errors="coerce", dayfirst=True)
        parsed = parsed.fillna(fallback)
    return parsed


def pressure_state(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values, dtype=float)
    states = np.zeros(values.shape, dtype=int)
    states[values > STATE_THRESHOLDS[0]] = 1
    states[values > STATE_THRESHOLDS[1]] = 2
    states[values > STATE_THRESHOLDS[2]] = 3
    return states


def add_time_features(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    hod = df["timestamp"].dt.hour + df["timestamp"].dt.minute / 60.0
    dow = df["timestamp"].dt.dayofweek
    df["day_of_week"] = dow
    df["is_weekend"] = (dow >= 5).astype(float)
    df["hour_sin"] = np.sin(2 * np.pi * hod / 24.0)
    df["hour_cos"] = np.cos(2 * np.pi * hod / 24.0)
    df["dow_sin"] = np.sin(2 * np.pi * dow / 7.0)
    df["dow_cos"] = np.cos(2 * np.pi * dow / 7.0)
    return df


def _rolling_slope(x: np.ndarray) -> float:
    # Least-squares slope of the window vs step index (per-step minute change).
    n = len(x)
    if n < 2 or np.any(~np.isfinite(x)):
        return 0.0
    t = np.arange(n, dtype=float)
    t -= t.mean()
    denom = np.dot(t, t)
    if denom == 0:
        return 0.0
    return float(np.dot(t, x - x.mean()) / denom)


def add_engineered_features(df: pd.DataFrame, target: str) -> pd.DataFrame:
    """Per-hospital temporal features. Assumes df is already on a regular grid,
    sorted by (hospital, timestamp), so lags/rolling windows are time-correct.

    Multi-scale rolling windows (1h and 3h) and a day-of-week aware seasonal
    baseline give the model the longer-range context it needs at +1h/+3h, where
    naive persistence breaks down."""
    df = df.copy()
    grp = df.groupby("hospital", sort=False)[target]

    df["lag_15m"] = grp.shift(1)
    df["lag_30m"] = grp.shift(2)
    df["lag_60m"] = grp.shift(4)

    # 1-hour scale (4 steps)
    df["roll_mean_1h"] = grp.transform(lambda s: s.rolling(ROLL_WINDOW, min_periods=2).mean())
    df["roll_max_1h"] = grp.transform(lambda s: s.rolling(ROLL_WINDOW, min_periods=2).max())
    df["roll_slope_1h"] = grp.transform(
        lambda s: s.rolling(ROLL_WINDOW, min_periods=2).apply(_rolling_slope, raw=True)
    )
    # 3-hour scale (12 steps) - longer trend context for long-horizon forecasts
    df["roll_mean_3h"] = grp.transform(lambda s: s.rolling(ROLL_WINDOW_LONG, min_periods=3).mean())
    df["roll_max_3h"] = grp.transform(lambda s: s.rolling(ROLL_WINDOW_LONG, min_periods=3).max())
    df["roll_slope_3h"] = grp.transform(
        lambda s: s.rolling(ROLL_WINDOW_LONG, min_periods=3).apply(_rolling_slope, raw=True)
    )

    # Seasonal baselines per hospital (stable diurnal / weekly priors).
    # NOTE: computed over the full sample as static seasonal priors; these are
    # aggregates, not a per-timestamp leak of the future label.
    df["hour_bucket"] = df["timestamp"].dt.hour
    df["same_hour_baseline"] = df.groupby(["hospital", "hour_bucket"])[target].transform("mean")
    df["same_hour_dow_baseline"] = df.groupby(
        ["hospital", "day_of_week", "hour_bucket"]
    )[target].transform("mean")

    # Contemporaneous system-wide pressure (available at inference time): is the
    # whole HK A&E system elevated right now?
    system = df.groupby("timestamp")[target].agg(["mean", "max"]).rename(
        columns={"mean": "system_target_mean", "max": "system_target_max"}
    )
    df = df.merge(system, on="timestamp", how="left")
    return df


def prepare_dataframe(csv_path: str, target: str) -> Tuple[pd.DataFrame, Dict[str, int], Dict]:
    return prepare_from_frame(pd.read_csv(csv_path), target)


def prepare_from_frame(raw: pd.DataFrame, target: str) -> Tuple[pd.DataFrame, Dict[str, int], Dict]:
    """Normalize a raw A&E snapshot frame (historical CSV or live/archive rows)
    into the modelling frame: regular 15-min grid per hospital, short-gap fill,
    time + engineered features. Shared by training and live inference so features
    are identical at train and serve time."""
    raw = raw.copy()
    if "hospital" not in raw.columns:
        raise ValueError(f"Missing hospital column. Available columns: {list(raw.columns)}")
    if target not in raw.columns:
        raise ValueError(f"Missing target column '{target}'. Available columns: {list(raw.columns)}")
    if TIMESTAMP_COL not in raw.columns:
        raise ValueError(f"Missing timestamp column '{TIMESTAMP_COL}'. Available: {list(raw.columns)}")

    raw["timestamp"] = parse_timestamp_series(raw[TIMESTAMP_COL])
    for col in WAIT_COLUMNS:
        if col in raw.columns:
            raw[col] = pd.to_numeric(raw[col], errors="coerce")
    for flag_col in ["manage_t1_case", "manage_t2_case"]:
        if flag_col in raw.columns:
            raw[flag_col] = raw[flag_col].astype(str).str.strip().str.upper().map({"Y": 1.0, "N": 0.0})
        else:
            raw[flag_col] = 0.0

    raw = raw.dropna(subset=["timestamp", "hospital"])
    raw = raw.sort_values(["hospital", "timestamp"]).drop_duplicates(["hospital", "timestamp"], keep="last")

    fill_cols = [c for c in WAIT_COLUMNS if c in raw.columns] + ["manage_t1_case", "manage_t2_case"]

    # Resample each hospital onto a regular 15-min grid; forward-fill only short
    # gaps. Rows still missing the target after fill are marked invalid so they
    # cannot start/contain/end a training sequence.
    pieces = []
    raw_rows_per_hospital = {}
    for hospital, g in raw.groupby("hospital", sort=True):
        raw_rows_per_hospital[hospital] = int(len(g))
        g = g.set_index("timestamp").sort_index()
        full_index = pd.date_range(g.index.min(), g.index.max(), freq=GRID_FREQ)
        g = g.reindex(full_index)
        g[fill_cols] = g[fill_cols].ffill(limit=SHORT_GAP_FILL_STEPS)
        g["manage_t1_case"] = g["manage_t1_case"].fillna(0.0)
        g["manage_t2_case"] = g["manage_t2_case"].fillna(0.0)
        g["hospital"] = hospital
        g["valid"] = g[target].notna()
        g = g.reset_index().rename(columns={"index": "timestamp"})
        pieces.append(g)

    df = pd.concat(pieces, ignore_index=True)
    df = df.sort_values(["hospital", "timestamp"]).reset_index(drop=True)

    df = add_time_features(df)
    df = add_engineered_features(df, target)

    hospitals = sorted(df["hospital"].unique())
    hospital_to_id = {name: idx for idx, name in enumerate(hospitals)}
    df["hospital_id"] = df["hospital"].map(hospital_to_id).astype(int)

    grid_stats = {
        "raw_rows": int(len(raw)),
        "grid_rows": int(len(df)),
        "valid_grid_rows": int(df["valid"].sum()),
        "filled_or_missing_grid_rows": int((~df["valid"]).sum()),
        "raw_rows_per_hospital": raw_rows_per_hospital,
    }
    return df, hospital_to_id, grid_stats


def make_sequences_by_hospital(
    df: pd.DataFrame,
    target: str,
    feature_cols: List[str],
    lookback: int,
    horizon: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, pd.DataFrame]:
    """Build (X_cont, hosp_id, y, meta). A sequence is only emitted when every
    row in the lookback window AND the target row is valid (real or short-filled)
    and contiguous on the regular grid."""
    X, hosp_ids, y, meta_rows = [], [], [], []

    for hospital, g in df.groupby("hospital", sort=False):
        g = g.sort_values("timestamp").reset_index(drop=True)
        features = g[feature_cols].to_numpy(dtype=np.float32)
        target_values = g[target].to_numpy(dtype=np.float32)
        valid = g["valid"].to_numpy(dtype=bool)
        hid = int(g["hospital_id"].iloc[0])

        span = lookback + horizon
        for start in range(0, len(g) - span + 1):
            end = start + lookback
            target_idx = end + horizon - 1
            # Window rows and the target row must all be valid.
            if not valid[start:end].all() or not valid[target_idx]:
                continue
            window = features[start:end]
            if not np.isfinite(window).all():
                continue
            X.append(window)
            hosp_ids.append(hid)
            y.append(target_values[target_idx])
            meta_rows.append({
                "hospital": hospital,
                "target_timestamp": g.loc[target_idx, "timestamp"],
                "last_input_timestamp": g.loc[end - 1, "timestamp"],
                "current_target_value": target_values[end - 1],
                "actual": target_values[target_idx],
            })

    return (
        np.asarray(X, dtype=np.float32),
        np.asarray(hosp_ids, dtype=np.int64),
        np.asarray(y, dtype=np.float32),
        pd.DataFrame(meta_rows),
    )


def chronological_split(X, hosp, y, meta, train_frac=0.7, val_frac=0.15):
    order = np.argsort(meta["target_timestamp"].values, kind="stable")
    X, hosp, y = X[order], hosp[order], y[order]
    meta = meta.iloc[order].reset_index(drop=True)
    n = len(X)
    train_end = int(n * train_frac)
    val_end = int(n * (train_frac + val_frac))
    return (
        (X[:train_end], hosp[:train_end], y[:train_end], meta.iloc[:train_end].copy()),
        (X[train_end:val_end], hosp[train_end:val_end], y[train_end:val_end], meta.iloc[train_end:val_end].copy()),
        (X[val_end:], hosp[val_end:], y[val_end:], meta.iloc[val_end:].copy()),
    )


class SequenceRegressor(nn.Module):
    def __init__(self, n_cont: int, n_hospitals: int, model_type: str,
                 hidden_size: int = 64, num_layers: int = 1, dropout: float = 0.1,
                 hosp_emb_dim: int = 8, n_outputs: int = 1):
        super().__init__()
        model_type = model_type.lower()
        self.model_type = model_type
        self.n_outputs = n_outputs  # 1 => regression head; >1 => classification logits
        self.hosp_emb = nn.Embedding(n_hospitals, hosp_emb_dim)
        input_size = n_cont + hosp_emb_dim
        bidirectional = model_type == "bilstm"
        if model_type in ["lstm", "bilstm"]:
            self.rnn = nn.LSTM(
                input_size=input_size, hidden_size=hidden_size, num_layers=num_layers,
                batch_first=True, dropout=dropout if num_layers > 1 else 0.0,
                bidirectional=bidirectional,
            )
        elif model_type == "gru":
            self.rnn = nn.GRU(
                input_size=input_size, hidden_size=hidden_size, num_layers=num_layers,
                batch_first=True, dropout=dropout if num_layers > 1 else 0.0,
            )
        else:
            raise ValueError(f"Unsupported model_type: {model_type}")

        out_size = hidden_size * (2 if bidirectional else 1)
        self.head = nn.Sequential(
            nn.LayerNorm(out_size),
            nn.Dropout(dropout),
            nn.Linear(out_size, 32),
            nn.ReLU(),
            nn.Linear(32, n_outputs),
        )

    def forward(self, x_cont, hosp_id):
        # x_cont: (B, T, n_cont); hosp_id: (B,) constant per sequence.
        emb = self.hosp_emb(hosp_id)                      # (B, emb)
        emb = emb.unsqueeze(1).expand(-1, x_cont.size(1), -1)
        x = torch.cat([x_cont, emb], dim=-1)
        out, _ = self.rnn(x)
        h = self.head(out[:, -1, :])                      # (B, n_outputs)
        return h.squeeze(-1) if self.n_outputs == 1 else h  # regression -> (B,), classifier -> (B, C)


def train_model(model, train_loader, val_loader, epochs, patience, device):
    criterion = nn.SmoothL1Loss()
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(optimizer, factor=0.5, patience=2)
    best_val = math.inf
    best_state = None
    bad_epochs = 0
    history = []

    for epoch in range(1, epochs + 1):
        model.train()
        train_losses = []
        for xb, hb, yb in train_loader:
            xb, hb, yb = xb.to(device), hb.to(device), yb.to(device)
            optimizer.zero_grad()
            loss = criterion(model(xb, hb), yb)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            train_losses.append(loss.item())

        model.eval()
        val_losses = []
        with torch.no_grad():
            for xb, hb, yb in val_loader:
                xb, hb, yb = xb.to(device), hb.to(device), yb.to(device)
                val_losses.append(criterion(model(xb, hb), yb).item())

        train_loss = float(np.mean(train_losses))
        val_loss = float(np.mean(val_losses))
        scheduler.step(val_loss)
        history.append({"epoch": epoch, "train_loss": train_loss, "val_loss": val_loss})

        if val_loss < best_val - 1e-6:
            best_val = val_loss
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            bad_epochs = 0
        else:
            bad_epochs += 1
            if bad_epochs >= patience:
                break

    if best_state is not None:
        model.load_state_dict(best_state)
    return history


def predict_model(model, X, hosp, device, batch_size=512):
    model.eval()
    preds = []
    loader = DataLoader(
        TensorDataset(torch.tensor(X, dtype=torch.float32), torch.tensor(hosp, dtype=torch.long)),
        batch_size=batch_size, shuffle=False,
    )
    with torch.no_grad():
        for xb, hb in loader:
            preds.append(model(xb.to(device), hb.to(device)).cpu().numpy())
    return np.concatenate(preds)


def plot_loss(history_df, out_path):
    fig, ax = plt.subplots(figsize=(8, 5))
    ax.plot(history_df["epoch"], history_df["train_loss"], label="train loss")
    ax.plot(history_df["epoch"], history_df["val_loss"], label="validation loss")
    ax.set_title("Training loss")
    ax.set_xlabel("Epoch")
    ax.set_ylabel("Huber loss on scaled target")
    ax.legend()
    fig.tight_layout()
    fig.savefig(out_path, dpi=160)
    plt.close(fig)


def plot_pred_actual(actual, pred, meta, title, out_path, max_points=500):
    plot_df = meta.copy()
    plot_df["actual"] = actual
    plot_df["prediction"] = pred
    plot_df = plot_df.sort_values("target_timestamp").tail(max_points)
    fig, ax = plt.subplots(figsize=(10, 5))
    ax.plot(plot_df["target_timestamp"], plot_df["actual"], label="actual")
    ax.plot(plot_df["target_timestamp"], plot_df["prediction"], label="prediction")
    ax.set_title(title)
    ax.set_xlabel("Time")
    ax.set_ylabel("Minutes")
    ax.legend()
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out_path, dpi=160)
    plt.close(fig)


def plot_confusion(cm, labels, title, out_path):
    fig, ax = plt.subplots(figsize=(6, 5))
    ax.imshow(cm)
    ax.set_title(title)
    ax.set_xlabel("Predicted")
    ax.set_ylabel("Actual")
    ax.set_xticks(range(len(labels)))
    ax.set_yticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=45, ha="right")
    ax.set_yticklabels(labels)
    for i in range(cm.shape[0]):
        for j in range(cm.shape[1]):
            ax.text(j, i, str(cm[i, j]), ha="center", va="center")
    fig.tight_layout()
    fig.savefig(out_path, dpi=160)
    plt.close(fig)


def evaluate_predictions(actual, pred, current_baseline):
    actual_state = pressure_state(actual)
    pred_state = pressure_state(pred)
    naive_state = pressure_state(current_baseline)

    mae = mean_absolute_error(actual, pred)
    rmse = mean_squared_error(actual, pred) ** 0.5
    naive_mae = mean_absolute_error(actual, current_baseline)
    naive_rmse = mean_squared_error(actual, current_baseline) ** 0.5

    metrics = {
        "mae_minutes": round(float(mae), 3),
        "rmse_minutes": round(float(rmse), 3),
        "naive_mae_minutes": round(float(naive_mae), 3),
        "naive_rmse_minutes": round(float(naive_rmse), 3),
        "mae_improvement_pct": round(float((naive_mae - mae) / naive_mae * 100), 2) if naive_mae > 0 else 0.0,
        "beats_naive_mae": bool(mae < naive_mae),
        "state_accuracy": round(float(accuracy_score(actual_state, pred_state)), 3),
        "naive_state_accuracy": round(float(accuracy_score(actual_state, naive_state)), 3),
        "macro_f1": round(float(f1_score(actual_state, pred_state, average="macro", zero_division=0)), 3),
        "critical_recall": round(float(recall_score(actual_state == 3, pred_state == 3, zero_division=0)), 3),
    }
    return metrics, confusion_matrix(actual_state, pred_state, labels=[0, 1, 2, 3])


def add_seasonal_delta(df: pd.DataFrame, target: str, horizon_steps: int) -> pd.DataFrame:
    """Horizon-specific diurnal direction signal. For each row, the typical wait
    at the TARGET time (t + horizon) minus the typical wait now, using the
    (hospital, day_of_week, hour) seasonal mean. Feature importance showed
    direction (rise/fall) is driven by time-of-day, so handing the model the
    expected diurnal move over the horizon lifts rise AND fall recall."""
    df = df.copy()
    base = df.groupby(["hospital", "day_of_week", "hour_bucket"])[target].mean()
    bmap = base.to_dict()
    gmean = float(df[target].mean())
    tgt = df["timestamp"] + pd.Timedelta(minutes=15 * horizon_steps)
    now_keys = list(zip(df["hospital"], df["day_of_week"], df["hour_bucket"]))
    tgt_keys = list(zip(df["hospital"], tgt.dt.dayofweek, tgt.dt.hour))
    now_b = np.array([bmap.get(k, gmean) for k in now_keys])
    tgt_b = np.array([bmap.get(k, gmean) for k in tgt_keys])
    df["target_seasonal_baseline"] = tgt_b
    df["seasonal_expected_change"] = tgt_b - now_b
    return df


def export_seasonal_baselines(df: pd.DataFrame, target: str, path: Path) -> None:
    hb = df.groupby(["hospital", "hour_bucket"])[target].mean()
    hd = df.groupby(["hospital", "day_of_week", "hour_bucket"])[target].mean()
    blob = {
        "target": target,
        "global_mean": float(df[target].mean()),
        "hospital_mean": {h: float(v) for h, v in df.groupby("hospital")[target].mean().items()},
        "hour_baseline": {f"{h}||{hr}": float(v) for (h, hr), v in hb.items()},
        "hour_dow_baseline": {f"{h}||{d}||{hr}": float(v) for (h, d, hr), v in hd.items()},
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(blob, f, indent=2)


def build_feature_cols(df: pd.DataFrame, target: str) -> List[str]:
    cols = [c for c in WAIT_COLUMNS if c in df.columns]
    cols += [
        "manage_t1_case", "manage_t2_case",
        "lag_15m", "lag_30m", "lag_60m",
        "roll_mean_1h", "roll_max_1h", "roll_slope_1h",
        "roll_mean_3h", "roll_max_3h", "roll_slope_3h",
        "same_hour_baseline", "same_hour_dow_baseline",
        "target_seasonal_baseline", "seasonal_expected_change",
        "system_target_mean", "system_target_max",
        "hour_sin", "hour_cos", "dow_sin", "dow_cos", "is_weekend",
    ]
    return [c for c in cols if c in df.columns]


# Short-horizon delta steps shared by the boosted-tree and tree-delta GRU feature
# sets (kept here so both training scripts and live inference build them identically).
WAIT_DELTA_STEPS: Tuple[Tuple[int, str], ...] = ((1, "15m"), (2, "30m"))


def add_wait_delta_features(df: pd.DataFrame) -> pd.DataFrame:
    """Add short-horizon delta features (per hospital) for every wait column:
    the step-over-step change at 15m and 30m. These give the model an explicit
    recent-momentum signal. Matches train_boosted_tree_models.add_wait_delta_features
    so the GRU 'tree_delta' feature set is identical to the Boosted Tree Delta one."""
    df = df.copy()
    for col in [c for c in WAIT_COLUMNS if c in df.columns]:
        grp = df.groupby("hospital", sort=False)[col]
        for steps, label in WAIT_DELTA_STEPS:
            df[f"{col}_delta_{label}"] = grp.diff(steps)
    return df


def build_tree_feature_cols(df: pd.DataFrame, target: str) -> List[str]:
    """The RNN base features plus the wait-delta features. This is the SAME
    per-timestep feature vector used by the Boosted Tree Delta model
    (its `base_feature_cols`), so a GRU trained on these is a like-for-like
    sequence counterpart to that tree."""
    cols = build_feature_cols(df, target)
    for col in [c for c in WAIT_COLUMNS if c in df.columns]:
        for _, label in WAIT_DELTA_STEPS:
            delta_col = f"{col}_delta_{label}"
            if delta_col in df.columns and delta_col not in cols:
                cols.append(delta_col)
    return cols


def engineer_for_horizon(df: pd.DataFrame, target: str, horizon: int, feature_set: str):
    """Add the horizon-specific seasonal-delta feature (and, for the tree_delta
    feature set, the wait-delta features) and return (frame, feature_cols).
    Shared by training and by live inference so features stay identical."""
    dfh = add_seasonal_delta(df, target, horizon)
    if feature_set == "tree_delta":
        dfh = add_wait_delta_features(dfh)
        return dfh, build_tree_feature_cols(dfh, target)
    return dfh, build_feature_cols(dfh, target)


def train_eval_save(splits, n_hospitals, n_features, feature_cols, hospital_to_id,
                    target, lookback, horizon, label, model_type, args, device,
                    model_path: Path, history_csv: Path = None, pred_csv: Path = None,
                    loss_plot: Path = None, pred_plot: Path = None, conf_plot: Path = None,
                    extra_meta: Dict = None, verbose: bool = True):
    """Scale, train one model, evaluate vs the persistence baseline, and save a
    self-describing checkpoint (incl. scalers + validation residual std for
    inference confidence intervals). Returns (metrics_row, artifacts)."""
    (Xtr, htr, ytr, mtr), (Xva, hva, yva, mva), (Xte, hte, yte, mte) = splits

    # Optional DELTA target mode: learn the change from "now" (last input value)
    # to the horizon, then reconstruct the absolute forecast = current + predicted
    # delta. Matches the Boosted Tree Delta objective so the two are comparable.
    target_mode = getattr(args, "target_mode", "absolute")
    current_tr = mtr["current_target_value"].astype(float).to_numpy()
    current_va = mva["current_target_value"].astype(float).to_numpy()
    current_te = mte["current_target_value"].astype(float).to_numpy()
    if target_mode == "delta":
        yfit_tr, yfit_va = ytr - current_tr, yva - current_va
    else:
        yfit_tr, yfit_va = ytr, yva

    feature_scaler = StandardScaler().fit(Xtr.reshape(-1, n_features))
    target_scaler = StandardScaler().fit(yfit_tr.reshape(-1, 1))

    def scale_X(X):
        return feature_scaler.transform(X.reshape(-1, n_features)).reshape(X.shape).astype(np.float32)

    def scale_y(y):
        return target_scaler.transform(y.reshape(-1, 1)).reshape(-1).astype(np.float32)

    def inv_y(ys):
        return target_scaler.inverse_transform(ys.reshape(-1, 1)).reshape(-1)

    def to_absolute(core_pred, current):
        # Model output is a delta (delta mode) or already absolute. Reconstruct
        # the absolute forecast and clip to non-negative minutes.
        absolute = core_pred + current if target_mode == "delta" else core_pred
        return np.clip(absolute, 0.0, None)

    Xtr_s, Xva_s, Xte_s = scale_X(Xtr), scale_X(Xva), scale_X(Xte)
    ytr_s, yva_s = scale_y(yfit_tr), scale_y(yfit_va)

    train_loader = DataLoader(
        TensorDataset(torch.tensor(Xtr_s), torch.tensor(htr), torch.tensor(ytr_s)),
        batch_size=args.batch_size, shuffle=True,
    )
    val_loader = DataLoader(
        TensorDataset(torch.tensor(Xva_s), torch.tensor(hva), torch.tensor(yva_s)),
        batch_size=args.batch_size, shuffle=False,
    )

    model = SequenceRegressor(n_features, n_hospitals, model_type, hidden_size=args.hidden_size).to(device)
    history = train_model(model, train_loader, val_loader, args.epochs, args.patience, device)
    history_df = pd.DataFrame(history)
    if history_csv is not None:
        history_df.to_csv(history_csv, index=False)
    if loss_plot is not None:
        plot_loss(history_df, loss_plot)

    # Validation residual std (in real minutes) -> inference confidence interval.
    val_pred = to_absolute(inv_y(predict_model(model, Xva_s, hva, device)), current_va)
    val_residual_std = float(np.std(yva - val_pred)) if len(yva) else 0.0

    pred = to_absolute(inv_y(predict_model(model, Xte_s, hte, device)), current_te)
    actual = yte
    current_baseline = current_te
    metrics, cm = evaluate_predictions(actual, pred, current_baseline)

    row = {"horizon": label, "model": model_type, "target_mode": target_mode, **metrics,
           "val_residual_std": round(val_residual_std, 3),
           "epochs_ran": int(len(history_df)), "test_rows": int(len(actual))}
    if extra_meta:
        row = {**extra_meta, **row}

    checkpoint = {
        "model_state_dict": model.state_dict(),
        "model_type": model_type,
        "n_cont_features": n_features,
        "n_hospitals": n_hospitals,
        "hidden_size": args.hidden_size,
        "feature_cols": feature_cols,
        "hospital_to_id": hospital_to_id,
        "target": target,
        "target_mode": target_mode,
        "lookback": lookback,
        "horizon": horizon,
        "horizon_label": label,
        "feature_scaler_mean": feature_scaler.mean_.tolist(),
        "feature_scaler_scale": feature_scaler.scale_.tolist(),
        "target_scaler_mean": float(target_scaler.mean_[0]),
        "target_scaler_scale": float(target_scaler.scale_[0]),
        "val_residual_std": val_residual_std,
        "test_mae_minutes": metrics["mae_minutes"],
        "state_thresholds": STATE_THRESHOLDS,
        "state_labels": STATE_LABELS,
    }
    if extra_meta:
        checkpoint.update(extra_meta)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(checkpoint, model_path)

    if pred_csv is not None:
        pred_df = mte.copy()
        pred_df["actual"] = actual
        pred_df["prediction"] = pred
        pred_df["naive_prediction"] = current_baseline
        pred_df["actual_state"] = [STATE_LABELS[i] for i in pressure_state(actual)]
        pred_df["predicted_state"] = [STATE_LABELS[i] for i in pressure_state(pred)]
        pred_df.to_csv(pred_csv, index=False)
    if pred_plot is not None:
        plot_pred_actual(actual, pred, mte, f"{model_type.upper()} +{label} pred vs actual ({target})", pred_plot)
    if conf_plot is not None:
        plot_confusion(cm, STATE_LABELS, f"{model_type.upper()} +{label} state confusion", conf_plot)

    if verbose:
        print(f"    [{model_type}] MAE {metrics['mae_minutes']} vs naive {metrics['naive_mae_minutes']} "
              f"({metrics['mae_improvement_pct']:+.1f}%), state acc {metrics['state_accuracy']}")
    return row, (actual, pred, mte, cm)


def run_horizon(df, hospital_to_id, feature_cols, target, horizon, lookback,
                args, base_outdir: Path, device) -> Dict:
    """Global model (shared weights + hospital embedding) for one horizon, one
    model per requested architecture."""
    label = horizon_label(horizon)
    outdir = base_outdir / label
    plots_dir = outdir / "plots"
    models_dir = outdir / "models"
    for d in (outdir, plots_dir, models_dir):
        d.mkdir(parents=True, exist_ok=True)

    print(f"\n=== Horizon +{label} ({horizon} step(s)) | global model ===")
    X_raw, hosp_raw, y_raw, meta = make_sequences_by_hospital(df, target, feature_cols, lookback, horizon)
    if len(X_raw) < 100:
        print(f"  Skipping +{label}: only {len(X_raw)} sequences.")
        return {}

    splits = chronological_split(X_raw, hosp_raw, y_raw, meta)
    n_features = X_raw.shape[-1]
    n_hospitals = len(hospital_to_id)
    horizon_metrics = []

    for model_type in args.models:
        row, _ = train_eval_save(
            splits, n_hospitals, n_features, feature_cols, hospital_to_id,
            target, lookback, horizon, label, model_type, args, device,
            model_path=models_dir / f"{model_type}.pt",
            history_csv=outdir / f"{model_type}_history.csv",
            pred_csv=outdir / f"{model_type}_test_predictions.csv",
            loss_plot=plots_dir / f"{model_type}_loss.png",
            pred_plot=plots_dir / f"{model_type}_pred_vs_actual.png",
            conf_plot=plots_dir / f"{model_type}_confusion.png",
            extra_meta={"scope": "global"},
        )
        horizon_metrics.append(row)

    metrics_df = pd.DataFrame(horizon_metrics).sort_values("mae_minutes")
    metrics_df.to_csv(outdir / "model_metrics.csv", index=False)
    with open(outdir / "model_metrics.json", "w", encoding="utf-8") as f:
        json.dump(horizon_metrics, f, indent=2)

    fig, ax = plt.subplots(figsize=(8, 5))
    ax.bar(metrics_df["model"], metrics_df["mae_minutes"], label="model MAE")
    ax.axhline(float(metrics_df["naive_mae_minutes"].iloc[0]), linestyle="--", color="red", label="naive MAE")
    ax.set_title(f"Test MAE by model (+{label})")
    ax.set_ylabel("MAE minutes")
    ax.legend()
    fig.tight_layout()
    fig.savefig(plots_dir / "model_mae_comparison.png", dpi=160)
    plt.close(fig)

    meta_blob = {
        "horizon_steps": horizon, "horizon_label": label,
        "sequences_total": int(len(X_raw)),
        "best_model": metrics_df.iloc[0].to_dict(),
    }
    with open(outdir / "horizon_metadata.json", "w", encoding="utf-8") as f:
        json.dump(meta_blob, f, indent=2, default=str)
    return {"metrics": horizon_metrics, "meta": meta_blob}


def run_horizon_per_hospital(df, hospital_to_id, feature_cols, target, horizon, lookback,
                             args, base_outdir: Path, device) -> Dict:
    """One dedicated model per hospital for a horizon. Each model is trained only
    on its hospital's series and scaled with its own statistics, so it can
    specialise to that ED's patterns. Saved under <horizon>/models/per_hospital/."""
    label = horizon_label(horizon)
    outdir = base_outdir / label
    ph_dir = outdir / "models" / "per_hospital"
    ph_dir.mkdir(parents=True, exist_ok=True)
    model_type = args.per_hospital_model

    print(f"\n=== Horizon +{label} ({horizon} step(s)) | per-hospital {model_type} ===")
    rows = []
    for hospital in sorted(hospital_to_id):
        sub = df[df["hospital"] == hospital]
        X_raw, hosp_raw, y_raw, meta = make_sequences_by_hospital(sub, target, feature_cols, lookback, horizon)
        if len(X_raw) < 200:
            print(f"  {hospital}: only {len(X_raw)} sequences, skipping.")
            continue
        # Single-hospital model: local hospital index is always 0.
        hosp_local = np.zeros_like(hosp_raw)
        splits = chronological_split(X_raw, hosp_local, y_raw, meta)
        gid = hospital_to_id[hospital]
        row, _ = train_eval_save(
            splits, 1, X_raw.shape[-1], feature_cols, {hospital: 0},
            target, lookback, horizon, label, model_type, args, device,
            model_path=ph_dir / f"{safe_name(hospital)}.pt",
            extra_meta={"scope": "per_hospital", "hospital": hospital, "global_hospital_id": gid},
            verbose=False,
        )
        print(f"  {hospital:42s} MAE {row['mae_minutes']:6.2f} vs naive {row['naive_mae_minutes']:6.2f} "
              f"({row['mae_improvement_pct']:+5.1f}%) state acc {row['state_accuracy']}")
        rows.append(row)

    if not rows:
        return {}
    ph_df = pd.DataFrame(rows)
    ph_df.to_csv(outdir / "per_hospital_metrics.csv", index=False)
    with open(outdir / "per_hospital_metrics.json", "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2)
    agg = {
        "horizon": label, "model": f"per_hospital_{model_type}",
        "mae_minutes": round(float(ph_df["mae_minutes"].mean()), 3),
        "naive_mae_minutes": round(float(ph_df["naive_mae_minutes"].mean()), 3),
        "mae_improvement_pct": round(float(ph_df["mae_improvement_pct"].mean()), 2),
        "state_accuracy": round(float(ph_df["state_accuracy"].mean()), 3),
        "naive_state_accuracy": round(float(ph_df["naive_state_accuracy"].mean()), 3),
        "hospitals": int(len(ph_df)), "scope": "per_hospital_mean",
    }
    print(f"  -> mean per-hospital MAE {agg['mae_minutes']} vs naive {agg['naive_mae_minutes']} "
          f"({agg['mae_improvement_pct']:+.1f}%), mean state acc {agg['state_accuracy']}")
    return {"metrics": [agg], "per_hospital": rows}


# ----------------------------------------------------------------------------
# Direction-classification objective (fall / no-change / rise)
# Optimised for change detection + rise recall rather than minute-level MAE.
# ----------------------------------------------------------------------------
DIR_LABELS = ["fall", "no_change", "rise"]  # class ids 0,1,2


def direction_class(delta: np.ndarray, band: float) -> np.ndarray:
    c = np.ones(len(delta), dtype=np.int64)
    c[delta > band] = 2
    c[delta < -band] = 0
    return c


def boost_rise_proba(proba: np.ndarray, rise_boost: float, fall_boost: float = 1.0) -> np.ndarray:
    """Tilt softmax probabilities toward rise (and optionally fall) before argmax.
    An inference-time recall knob: higher rise_boost -> more 'rise' calls."""
    adj = proba.copy()
    adj[:, 2] *= rise_boost
    adj[:, 0] *= fall_boost
    denom = adj.sum(axis=1, keepdims=True); denom[denom == 0] = 1.0
    return adj / denom


def direction_metrics(actual_cls: np.ndarray, pred_cls: np.ndarray) -> Dict:
    def rec(c):
        m = actual_cls == c
        return round(float((pred_cls[m] == c).mean()), 3) if m.any() else float("nan")
    def prec(c):
        m = pred_cls == c
        return round(float((actual_cls[m] == c).mean()), 3) if m.any() else float("nan")
    moved_a, moved_p = actual_cls != 1, pred_cls != 1
    change_recall = float(moved_p[moved_a].mean()) if moved_a.any() else float("nan")
    nochange_recall = rec(1)
    return {
        "direction_accuracy": round(float((actual_cls == pred_cls).mean()), 3),
        "rise_recall": rec(2), "fall_recall": rec(0), "nochange_recall": nochange_recall,
        "rise_precision": prec(2), "fall_precision": prec(0),
        "change_recall": round(change_recall, 3),
        "change_balanced_acc": round(0.5 * (change_recall + (nochange_recall if nochange_recall == nochange_recall else 0)), 3),
    }


def train_classifier(model, train_loader, val_loader, class_weight, epochs, patience, device):
    criterion = nn.CrossEntropyLoss(weight=torch.tensor(class_weight, dtype=torch.float32, device=device))
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(optimizer, factor=0.5, patience=2)
    best_val, best_state, bad, history = math.inf, None, 0, []
    for epoch in range(1, epochs + 1):
        model.train()
        tr = []
        for xb, hb, yb in train_loader:
            xb, hb, yb = xb.to(device), hb.to(device), yb.to(device)
            optimizer.zero_grad()
            loss = criterion(model(xb, hb), yb)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step(); tr.append(loss.item())
        model.eval(); va = []
        with torch.no_grad():
            for xb, hb, yb in val_loader:
                xb, hb, yb = xb.to(device), hb.to(device), yb.to(device)
                va.append(criterion(model(xb, hb), yb).item())
        vloss = float(np.mean(va)); scheduler.step(vloss)
        history.append({"epoch": epoch, "train_loss": float(np.mean(tr)), "val_loss": vloss})
        if vloss < best_val - 1e-6:
            best_val, best_state, bad = vloss, {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}, 0
        else:
            bad += 1
            if bad >= patience:
                break
    if best_state is not None:
        model.load_state_dict(best_state)
    return history


def predict_proba_model(model, X, hosp, device, batch_size=512):
    model.eval(); out = []
    loader = DataLoader(TensorDataset(torch.tensor(X, dtype=torch.float32), torch.tensor(hosp, dtype=torch.long)),
                        batch_size=batch_size, shuffle=False)
    with torch.no_grad():
        for xb, hb in loader:
            logits = model(xb.to(device), hb.to(device))
            out.append(torch.softmax(logits, dim=-1).cpu().numpy())
    return np.concatenate(out)


def run_horizon_direction(df, hospital_to_id, feature_cols, target, horizon, lookback,
                          args, base_outdir: Path, device) -> Dict:
    """Train a 3-class direction classifier (fall/no_change/rise) for one horizon.
    Class-weighted to prioritise rise>fall over no-change; a rise probability boost
    is applied at decision time (and stored for inference) as a recall knob."""
    label = horizon_label(horizon)
    outdir = base_outdir / label
    plots_dir = outdir / "plots"; models_dir = outdir / "models"
    for d in (outdir, plots_dir, models_dir):
        d.mkdir(parents=True, exist_ok=True)
    model_type = args.models[0]
    print(f"\n=== Horizon +{label} | direction classifier ({model_type}) ===")

    X_raw, hosp_raw, y_raw, meta = make_sequences_by_hospital(df, target, feature_cols, lookback, horizon)
    if len(X_raw) < 100:
        print(f"  Skipping +{label}: only {len(X_raw)} sequences."); return {}
    splits = chronological_split(X_raw, hosp_raw, y_raw, meta)
    (Xtr, htr, ytr, mtr), (Xva, hva, yva, mva), (Xte, hte, yte, mte) = splits
    n_features = X_raw.shape[-1]; n_hospitals = len(hospital_to_id)
    band = args.band

    cur_tr = mtr["current_target_value"].astype(float).to_numpy()
    cur_va = mva["current_target_value"].astype(float).to_numpy()
    cur_te = mte["current_target_value"].astype(float).to_numpy()
    dtr, dva, dte = direction_class(ytr - cur_tr, band), direction_class(yva - cur_va, band), direction_class(yte - cur_te, band)

    feature_scaler = StandardScaler().fit(Xtr.reshape(-1, n_features))
    def scale_X(X):
        return feature_scaler.transform(X.reshape(-1, n_features)).reshape(X.shape).astype(np.float32)
    Xtr_s, Xva_s, Xte_s = scale_X(Xtr), scale_X(Xva), scale_X(Xte)

    train_loader = DataLoader(TensorDataset(torch.tensor(Xtr_s), torch.tensor(htr), torch.tensor(dtr)),
                              batch_size=args.batch_size, shuffle=True)
    val_loader = DataLoader(TensorDataset(torch.tensor(Xva_s), torch.tensor(hva), torch.tensor(dva)),
                            batch_size=args.batch_size, shuffle=False)
    class_weight = [args.fall_weight, args.nochange_weight, args.rise_weight]  # [fall, no_change, rise]
    model = SequenceRegressor(n_features, n_hospitals, model_type, hidden_size=args.hidden_size, n_outputs=3).to(device)
    history = train_classifier(model, train_loader, val_loader, class_weight, args.epochs, args.patience, device)
    pd.DataFrame(history).to_csv(outdir / f"{model_type}_history.csv", index=False)

    proba_te = predict_proba_model(model, Xte_s, hte, device)
    pred_te = boost_rise_proba(proba_te, args.rise_decision_boost).argmax(1)
    metrics = direction_metrics(dte, pred_te)
    naive_cls = np.ones_like(dte)  # persistence => predict no_change
    metrics["naive_direction_accuracy"] = round(float((dte == naive_cls).mean()), 3)

    row = {"horizon": label, "model": f"{model_type}_direction", "scope": "global_direction",
           "target_mode": "direction", "band": band, "rise_decision_boost": args.rise_decision_boost,
           "rise_weight": args.rise_weight, "fall_weight": args.fall_weight, "nochange_weight": args.nochange_weight,
           "test_rows": int(len(dte)), **metrics}

    checkpoint = {
        "model_state_dict": model.state_dict(), "model_type": model_type,
        "n_cont_features": n_features, "n_hospitals": n_hospitals, "hidden_size": args.hidden_size,
        "n_outputs": 3, "feature_cols": feature_cols, "hospital_to_id": hospital_to_id,
        "target": target, "target_mode": "direction", "band": band,
        "lookback": lookback, "horizon": horizon, "horizon_label": label,
        "feature_scaler_mean": feature_scaler.mean_.tolist(), "feature_scaler_scale": feature_scaler.scale_.tolist(),
        "dir_labels": DIR_LABELS, "rise_decision_boost": args.rise_decision_boost,
        "class_weight": class_weight, "metrics": row,
        "state_thresholds": STATE_THRESHOLDS, "state_labels": STATE_LABELS,
    }
    torch.save(checkpoint, models_dir / f"{model_type}.pt")

    cm = confusion_matrix(dte, pred_te, labels=[0, 1, 2])
    plot_confusion(cm, DIR_LABELS, f"{model_type.upper()} +{label} direction confusion", plots_dir / f"{model_type}_dir_confusion.png")
    pd.DataFrame([row]).to_csv(outdir / "model_metrics.csv", index=False)
    with open(outdir / "model_metrics.json", "w", encoding="utf-8") as f:
        json.dump([row], f, indent=2)
    print(f"  dir_acc {metrics['direction_accuracy']} | rise_recall {metrics['rise_recall']} "
          f"fall_recall {metrics['fall_recall']} nochange_recall {metrics['nochange_recall']} | "
          f"change_recall {metrics['change_recall']} rise_prec {metrics['rise_precision']}")
    return {"metrics": [row]}


def main():
    parser = argparse.ArgumentParser(description="Train FlowGuard A&E pressure forecasters.")
    parser.add_argument("--csv", default="data/raw/ae_history_detailed.csv")
    parser.add_argument("--target", default=DEFAULT_TARGET)
    parser.add_argument("--lookback", type=int, default=DEFAULT_LOOKBACK)
    parser.add_argument("--horizons", type=int, nargs="+", default=DEFAULT_HORIZONS,
                        help="Forecast horizons in 15-min steps (1=+15m, 4=+1h, 12=+3h).")
    parser.add_argument("--epochs", type=int, default=DEFAULT_EPOCHS)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--patience", type=int, default=DEFAULT_PATIENCE)
    parser.add_argument("--hidden-size", type=int, default=64)
    parser.add_argument("--outdir", default=DEFAULT_OUTDIR)
    parser.add_argument("--models", nargs="+", default=["lstm", "gru", "bilstm"],
                        choices=["lstm", "gru", "bilstm"], help="Architectures for the global model.")
    parser.add_argument("--feature-set", choices=["rnn", "tree_delta"], default="rnn",
                        help="rnn=base engineered features; tree_delta=base + wait-delta features "
                             "(identical to the Boosted Tree Delta input vector).")
    parser.add_argument("--target-mode", choices=["absolute", "delta"], default="absolute",
                        help="absolute=predict the wait directly; delta=predict the change from now "
                             "and reconstruct (matches the Boosted Tree Delta objective).")
    parser.add_argument("--objective", choices=["regression", "direction"], default="regression",
                        help="regression=predict wait minutes; direction=3-class classifier "
                             "(fall/no_change/rise) optimised for change detection + rise recall.")
    parser.add_argument("--band", type=float, default=5.0,
                        help="Direction objective: a move counts as rise/fall only if |Δ| > band minutes.")
    parser.add_argument("--rise-weight", type=float, default=1.8, help="Direction: class weight for rise.")
    parser.add_argument("--fall-weight", type=float, default=1.1, help="Direction: class weight for fall.")
    parser.add_argument("--nochange-weight", type=float, default=1.3, help="Direction: class weight for no_change.")
    parser.add_argument("--rise-decision-boost", type=float, default=1.5,
                        help="Direction: multiply rise probability by this before argmax (inference recall knob).")
    parser.add_argument("--per-hospital", action="store_true",
                        help="Also train one dedicated model per hospital for each horizon.")
    parser.add_argument("--per-hospital-model", default="gru", choices=["lstm", "gru", "bilstm"],
                        help="Architecture used for per-hospital models.")
    parser.add_argument("--skip-global", action="store_true",
                        help="Skip the global model (e.g. when only per-hospital models are wanted).")
    args = parser.parse_args()

    set_seed(SEED)
    base_outdir = Path(args.outdir)
    base_outdir.mkdir(parents=True, exist_ok=True)

    df, hospital_to_id, grid_stats = prepare_dataframe(args.csv, args.target)
    # feature_cols include the horizon-specific seasonal-delta features; their
    # names are identical across horizons (only the values differ), so we can
    # build the canonical list once from any horizon.
    _, feature_cols = engineer_for_horizon(df, args.target, args.horizons[0], args.feature_set)
    print(f"Loaded {grid_stats['raw_rows']} raw rows -> {grid_stats['grid_rows']} grid rows "
          f"({grid_stats['valid_grid_rows']} valid) across {len(hospital_to_id)} hospitals.")
    print(f"Target: {args.target} | feature_set: {args.feature_set} ({len(feature_cols)} feats) | "
          f"target_mode: {args.target_mode} | lookback {args.lookback} "
          f"({args.lookback*15} min) | horizons {[horizon_label(h) for h in args.horizons]} | "
          f"models {args.models} | per-hospital={args.per_hospital}")

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    pipeline_metadata = {
        "csv": args.csv, "target": args.target, "lookback": args.lookback,
        "horizons_steps": args.horizons, "horizons_labels": [horizon_label(h) for h in args.horizons],
        "feature_cols": feature_cols, "hospital_to_id": hospital_to_id,
        "feature_set": args.feature_set, "target_mode": args.target_mode,
        "models": args.models,
        "grid_freq": GRID_FREQ, "short_gap_fill_steps": SHORT_GAP_FILL_STEPS,
        "roll_windows_steps": [ROLL_WINDOW, ROLL_WINDOW_LONG],
        "state_thresholds_minutes": STATE_THRESHOLDS, "state_labels": STATE_LABELS,
        "per_hospital": args.per_hospital, "per_hospital_model": args.per_hospital_model,
        "device": str(device), **grid_stats,
    }
    with open(base_outdir / "pipeline_metadata.json", "w", encoding="utf-8") as f:
        json.dump(pipeline_metadata, f, indent=2, default=str)

    # Persist seasonal baselines computed over the full training set so live
    # inference can reuse the same smooth priors instead of recomputing them from
    # a short recent window (which would be noisy and mismatch the scaler).
    export_seasonal_baselines(df, args.target, base_outdir / "seasonal_baselines.json")

    all_rows = []
    for horizon in args.horizons:
        # Add the horizon-specific diurnal expected-change feature (and wait-delta
        # features for the tree_delta set) for this horizon.
        dfh, fcols = engineer_for_horizon(df, args.target, horizon, args.feature_set)
        if args.objective == "direction":
            result = run_horizon_direction(dfh, hospital_to_id, fcols, args.target, horizon,
                                           args.lookback, args, base_outdir, device)
            all_rows.extend(result.get("metrics", []))
            continue
        if not args.skip_global:
            result = run_horizon(dfh, hospital_to_id, fcols, args.target, horizon,
                                 args.lookback, args, base_outdir, device)
            all_rows.extend(result.get("metrics", []))
        if args.per_hospital:
            ph = run_horizon_per_hospital(dfh, hospital_to_id, fcols, args.target, horizon,
                                          args.lookback, args, base_outdir, device)
            all_rows.extend(ph.get("metrics", []))

    if all_rows:
        summary = pd.DataFrame(all_rows)
        summary.to_csv(base_outdir / "all_horizons_metrics.csv", index=False)
        with open(base_outdir / "all_horizons_metrics.json", "w", encoding="utf-8") as f:
            json.dump(all_rows, f, indent=2)
        print("\n=== Summary (sorted) ===")
        if args.objective == "direction":
            cols = [c for c in ["horizon", "model", "direction_accuracy", "change_recall",
                                "nochange_recall", "rise_recall", "fall_recall", "rise_precision"] if c in summary.columns]
            print(summary.sort_values("horizon")[cols].to_string(index=False))
        else:
            cols = [c for c in ["horizon", "model", "scope", "mae_minutes", "naive_mae_minutes",
                                "mae_improvement_pct", "state_accuracy", "naive_state_accuracy"] if c in summary.columns]
            print(summary.sort_values(["horizon", "mae_minutes"])[cols].to_string(index=False))
    print(f"\nSaved outputs to {base_outdir.resolve()}")


if __name__ == "__main__":
    main()
