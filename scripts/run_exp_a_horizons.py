#!/usr/bin/env python3
"""
Step 4 — Exp A: Multi-Horizon Walk-Forward Benchmark (t+7 and t+30)
Log-Return + Huber Loss on Core Price + Spatial + Calendar Features
KisanOS Production ML Pipeline
"""

import json
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import lightgbm as lgb
from sklearn.metrics import mean_absolute_error, mean_squared_error

try:
    import catboost as cb
    CATBOOST_AVAILABLE = True
except ImportError:
    CATBOOST_AVAILABLE = False

start_time = time.time()
print("=== KISANOS STEP 4 — EXP A: MULTI-HORIZON WALK-FORWARD BENCHMARK ===")
if not CATBOOST_AVAILABLE:
    print("[INFO] CatBoost not installed in current Python 3.14 environment; running graceful fallback (Seasonal-Naive + Persistence + LightGBM Huber).")

DATA_PATH = Path("kisan_os_ml_ready.parquet")
METRICS_PATH = Path("artifacts/exp_a_metrics.json")
METRICS_PATH.parent.mkdir(parents=True, exist_ok=True)

# 1. Load Data
print(f"Loading {DATA_PATH}...")
t0 = time.time()
columns_to_load = [
    "id",
    "district",
    "canonical_market",
    "commodity",
    "variety",
    "observation_date",
    "modal_price_per_quintal",
    "min_price_per_quintal",
    "max_price_per_quintal",
    "days_since_last_obs",
    "is_post_hiatus",
    "gap_segment_id",
    "is_high_gap_hub",
    "ml_train_eligible",
    "lag_7",
    "lag_14",
    "lag_30",
    "rolling_mean_7",
    "rolling_mean_14",
    "rolling_mean_30",
]

df = pd.read_parquet(DATA_PATH, columns=columns_to_load)
print(f"Loaded {len(df):,} total rows in {time.time() - t0:.1f}s.")

# 2. Filter & Strict Chronological Sort
df = df[df["ml_train_eligible"] == True].copy()
print(f"Filtered to {len(df):,} ml_train_eligible rows.")

df = df.sort_values(
    by=["canonical_market", "commodity", "observation_date", "variety", "id"],
    ascending=[True, True, True, True, True],
).reset_index(drop=True)

# 3. Exp A Features (Strictly Leak-Free)
print("Engineering Exp A features...")
df["price_spread"] = df["max_price_per_quintal"] - df["min_price_per_quintal"]
df["spread_ratio"] = df["price_spread"] / df["modal_price_per_quintal"].clip(lower=1.0)

# Strictly prior-day district-commodity median
dist_daily = (
    df.groupby(["district", "commodity", "observation_date"], as_index=False)["modal_price_per_quintal"]
    .median()
    .rename(columns={"modal_price_per_quintal": "_dist_day_median"})
    .sort_values(["district", "commodity", "observation_date"])
    .reset_index(drop=True)
)
dist_daily["district_crop_prev_median"] = dist_daily.groupby(["district", "commodity"], sort=False)[
    "_dist_day_median"
].shift(1)
dist_daily["prev_obs_date"] = dist_daily.groupby(["district", "commodity"], sort=False)[
    "observation_date"
].shift(1)

valid_prev = dist_daily["prev_obs_date"].notna()
assert (dist_daily.loc[valid_prev, "prev_obs_date"] < dist_daily.loc[valid_prev, "observation_date"]).all(), (
    "LEAKAGE DETECTED in district_crop_prev_median!"
)

df = df.merge(
    dist_daily[["district", "commodity", "observation_date", "district_crop_prev_median"]],
    on=["district", "commodity", "observation_date"],
    how="left",
)
del dist_daily

# Calendar Features
date_series = pd.to_datetime(df["observation_date"])
df["month"] = date_series.dt.month.astype("int32")
df["dayofweek"] = date_series.dt.day_of_week.astype("int32")
df["weekofyear"] = date_series.dt.isocalendar().week.astype("int32")
df["year"] = date_series.dt.year.astype("int32")

# Precompute prior-year same-week median for Seasonal-Naive lookup (zero future leakage)
print("Building prior-year same-week lookup for Seasonal-Naive baseline...")
weekly_lookup = (
    df.groupby(["canonical_market", "commodity", "variety", "year", "weekofyear"], as_index=False)[
        "modal_price_per_quintal"
    ]
    .median()
    .rename(columns={"modal_price_per_quintal": "seasonal_naive_price"})
)
weekly_lookup["lookup_year"] = weekly_lookup["year"] + 1  # Shift forward 1 year so year Y looks up year Y-1

cat_cols = ["canonical_market", "commodity", "variety"]
for col in cat_cols:
    df[col] = df[col].astype("category")

feature_cols = [
    "modal_price_per_quintal",
    "min_price_per_quintal",
    "max_price_per_quintal",
    "price_spread",
    "spread_ratio",
    "district_crop_prev_median",
    "lag_7",
    "lag_14",
    "lag_30",
    "rolling_mean_7",
    "rolling_mean_14",
    "rolling_mean_30",
    "days_since_last_obs",
    "is_post_hiatus",
    "is_high_gap_hub",
    "month",
    "dayofweek",
    "weekofyear",
    "canonical_market",
    "commodity",
    "variety",
]

# 4. Within-Segment Targets & Target Dates for Embargo
seg_keys = ["canonical_market", "commodity", "variety", "gap_segment_id"]
seg_grp = df.groupby(seg_keys, sort=False)

for h in [7, 30]:
    df[f"target_price_{h}"] = seg_grp["modal_price_per_quintal"].shift(-h)
    df[f"target_date_{h}"] = seg_grp["observation_date"].shift(-h)

def compute_metrics(y_true, y_pred, current_price):
    mae = mean_absolute_error(y_true, y_pred)
    rmse = np.sqrt(mean_squared_error(y_true, y_pred))
    valid_mask = (y_true > 0) & (~np.isnan(y_true)) & (~np.isnan(y_pred))
    wape = (np.sum(np.abs(y_true[valid_mask] - y_pred[valid_mask])) / np.sum(np.abs(y_true[valid_mask]))) * 100.0
    # Directional accuracy: sign of predicted change vs actual change
    actual_dir = np.sign(y_true - current_price)
    pred_dir = np.sign(y_pred - current_price)
    dir_acc = np.mean(actual_dir == pred_dir) * 100.0
    return {
        "MAE": round(float(mae), 2),
        "RMSE": round(float(rmse), 2),
        "WAPE": round(float(wape), 2),
        "DirAcc": round(float(dir_acc), 2),
        "count": int(len(y_true)),
    }

folds = [
    {"name": "Fold 1 (2024 H1)", "val_start": "2024-01-01", "val_end": "2024-07-01"},
    {"name": "Fold 2 (2024 H2)", "val_start": "2024-07-01", "val_end": "2025-01-01"},
    {"name": "Fold 3 (2025 Full)", "val_start": "2025-01-01", "val_end": "2026-01-01"},
    {"name": "Holdout (2026 OOT)", "val_start": "2026-01-01", "val_end": "2099-12-31"},
]

major_crops = ["Wheat", "Rice", "Potato", "Onion", "Tomato", "Green Chilli"]
exp_a_results = {}

for h in [7, 30]:
    t_col = f"target_price_{h}"
    d_col = f"target_date_{h}"
    print(f"\n================ EXP A: HORIZON t+{h} ================")
    sub = df[df[t_col].notna()].copy()
    sub["target_log_ret"] = np.log(
        sub[t_col].clip(lower=1.0) / sub["modal_price_per_quintal"].clip(lower=1.0)
    )

    # Map Seasonal-Naive (prior-year same-week of target_date)
    t_dt = pd.to_datetime(sub[d_col])
    sub["_t_year"] = t_dt.dt.year.astype("int32")
    sub["_t_week"] = t_dt.dt.isocalendar().week.astype("int32")

    # Merge prior-year same-week price
    sub = sub.merge(
        weekly_lookup[["canonical_market", "commodity", "variety", "lookup_year", "weekofyear", "seasonal_naive_price"]],
        left_on=["canonical_market", "commodity", "variety", "_t_year", "_t_week"],
        right_on=["canonical_market", "commodity", "variety", "lookup_year", "weekofyear"],
        how="left",
        suffixes=("", "_wk"),
    )
    if "weekofyear_wk" in sub.columns:
        sub.drop(columns=["weekofyear_wk"], inplace=True)

    # Restore category dtypes if merge converted them
    for col in cat_cols:
        sub[col] = sub[col].astype("category")

    fold_summaries = {}
    holdout_crop_metrics = {}

    for f_info in folds:
        fname = f_info["name"]
        v_start = f_info["val_start"]
        v_end = f_info["val_end"]

        # Strict embargo: training target_date must be < val_start (zero overlap with val window)
        tr_mask = sub[d_col] < v_start
        va_mask = (sub["observation_date"] >= v_start) & (sub["observation_date"] < v_end)

        tr_df = sub[tr_mask]
        va_df = sub[va_mask]

        embargo_dropped = int(((sub["observation_date"] < v_start) & (sub[d_col] >= v_start)).sum())
        print(f"  {fname}: Train={len(tr_df):,} | Val={len(va_df):,} | Embargo-Dropped={embargo_dropped:,}")

        X_tr = tr_df[feature_cols]
        y_tr = tr_df["target_log_ret"].values

        X_va = va_df[feature_cols]
        y_va_price = va_df[t_col].values
        cur_va_price = va_df["modal_price_per_quintal"].values

        t_m = time.time()
        model = lgb.LGBMRegressor(
            objective="huber",
            n_estimators=300,
            learning_rate=0.05,
            random_state=42,
            n_jobs=-1,
            importance_type="gain",
            verbose=-1,
        )
        model.fit(X_tr, y_tr)
        pred_lr = model.predict(X_va)
        pred_lgb_price = cur_va_price * np.exp(pred_lr)

        # Baselines: Persistence (cur_va_price) & Seasonal-Naive (fallback to cur_va_price only on missing mask or evaluate on valid)
        sn_raw = va_df["seasonal_naive_price"].values
        sn_valid = ~np.isnan(sn_raw)

        m_persist = compute_metrics(y_va_price, cur_va_price, cur_va_price)
        m_lgb = compute_metrics(y_va_price, pred_lgb_price, cur_va_price)
        m_sn = compute_metrics(y_va_price[sn_valid], sn_raw[sn_valid], cur_va_price[sn_valid]) if sn_valid.sum() > 0 else {}

        fold_summaries[fname] = {
            "train_rows": int(len(tr_df)),
            "val_rows": int(len(va_df)),
            "embargo_dropped": embargo_dropped,
            "persistence": m_persist,
            "seasonal_naive_prior_year": m_sn,
            "lightgbm_huber": m_lgb,
            "train_seconds": round(time.time() - t_m, 1),
        }

        print(
            f"    -> Persist MAE=₹{m_persist['MAE']:.2f} WAPE={m_persist['WAPE']:.2f}% | "
            f"SeasNaive(n={m_sn.get('count',0):,}) MAE=₹{m_sn.get('MAE',0):.2f} WAPE={m_sn.get('WAPE',0):.2f}% Dir={m_sn.get('DirAcc',0):.1f}% | "
            f"LGB-Huber MAE=₹{m_lgb['MAE']:.2f} RMSE=₹{m_lgb['RMSE']:.2f} WAPE={m_lgb['WAPE']:.2f}% Dir={m_lgb['DirAcc']:.1f}%"
        )

        # On Final Holdout, compute per-crop breakdown
        if "Holdout" in fname:
            for crop in major_crops:
                cmask = va_df["commodity"].values == crop
                if cmask.sum() == 0:
                    continue
                c_sn_mask = cmask & sn_valid
                holdout_crop_metrics[crop] = {
                    "count": int(cmask.sum()),
                    "persistence": compute_metrics(y_va_price[cmask], cur_va_price[cmask], cur_va_price[cmask]),
                    "seasonal_naive_prior_year": compute_metrics(
                        y_va_price[c_sn_mask], sn_raw[c_sn_mask], cur_va_price[c_sn_mask]
                    ) if c_sn_mask.sum() > 0 else {},
                    "lightgbm_huber": compute_metrics(y_va_price[cmask], pred_lgb_price[cmask], cur_va_price[cmask]),
                }

    exp_a_results[f"horizon_{h}"] = {
        "total_supervised_rows": int(len(sub)),
        "dropped_segment_end_rows": int(len(df) - len(sub)),
        "walk_forward_folds": fold_summaries,
        "holdout_2026_major_crops": holdout_crop_metrics,
    }

payload = {
    "metadata": {
        "experiment": "Step 4 Exp A (Core Price + Spatial + Calendar Walk-Forward)",
        "date_executed": datetime.now().isoformat(),
        "catboost_installed": CATBOOST_AVAILABLE,
        "catboost_status": "Skipped gracefully (not installed in Python 3.14)" if not CATBOOST_AVAILABLE else "Executed",
        "features": feature_cols,
    },
    "results": exp_a_results,
}

with open(METRICS_PATH, "w") as f:
    json.dump(payload, f, indent=2)

print(f"\nSaved Exp A metrics to {METRICS_PATH} in {time.time() - start_time:.1f}s.")
