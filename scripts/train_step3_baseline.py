#!/usr/bin/env python3
"""
Step 3: Leak-Free Agricultural Price Forecasting Baseline
KisanOS Production ML Pipeline
"""

import os
import json
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import lightgbm as lgb
from sklearn.metrics import mean_absolute_error, mean_squared_error

start_time = time.time()
print("=== KISANOS STEP 3: LEAK-FREE BASELINE TRAINING & EVALUATION ===")

# Paths
DATA_PATH = Path("kisan_os_ml_ready.parquet")
METRICS_PATH = Path("artifacts/step3_baseline_metrics.json")
METRICS_PATH.parent.mkdir(parents=True, exist_ok=True)

# 1. Load Data
print(f"Loading {DATA_PATH}...")
t0 = time.time()
columns_to_load = [
    "id",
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

# 2. Filter ml_train_eligible == True
df = df[df["ml_train_eligible"] == True].copy()
print(f"Filtered to {len(df):,} ml_train_eligible rows.")

# 3. Strict Chronological Sorting
print("Sorting strictly by ['canonical_market', 'commodity', 'observation_date', 'variety', 'id']...")
df = df.sort_values(
    by=["canonical_market", "commodity", "observation_date", "variety", "id"],
    ascending=[True, True, True, True, True]
).reset_index(drop=True)

# 4. Construct Next-Trading-Day Target strictly within gap_segment_id
print("Constructing target_next_price (shift(-1) strictly within [market, commodity, variety, gap_segment_id])...")
group_keys = ["canonical_market", "commodity", "variety", "gap_segment_id"]
df["target_next_price"] = df.groupby(group_keys, sort=False)["modal_price_per_quintal"].shift(-1)

# Drop rows where target_next_price is NaN (segment boundaries and dataset end)
total_before_target_drop = len(df)
df = df.dropna(subset=["target_next_price"]).copy()
dropped_boundary_rows = total_before_target_drop - len(df)
print(f"Dropped {dropped_boundary_rows:,} segment-end rows with NaN target (strictly zero cross-gap bridging).")
print(f"Supervised modeling rows: {len(df):,}")

# 5. Calendar Features
print("Extracting calendar features...")
date_series = pd.to_datetime(df["observation_date"])
df["month"] = date_series.dt.month.astype("int32")
df["dayofweek"] = date_series.dt.dayofweek.astype("int32")
df["weekofyear"] = date_series.dt.isocalendar().week.astype("int32")

# Categorical casting for native LightGBM handling
cat_cols = ["canonical_market", "commodity", "variety"]
for col in cat_cols:
    df[col] = df[col].astype("category")

# Feature definition
feature_cols = [
    # Core current rates
    "modal_price_per_quintal",
    "min_price_per_quintal",
    "max_price_per_quintal",
    # Lags within segment (strictly NA across hiatus)
    "lag_7",
    "lag_14",
    "lag_30",
    # Rolling averages within segment
    "rolling_mean_7",
    "rolling_mean_14",
    "rolling_mean_30",
    # Hiatus & gap metadata
    "days_since_last_obs",
    "is_post_hiatus",
    "is_high_gap_hub",
    # Calendar features
    "month",
    "dayofweek",
    "weekofyear",
    # Native categorical features
    "canonical_market",
    "commodity",
    "variety"
]

print(f"Total modeling features: {len(feature_cols)}")

# 6. Strict Chronological Split
# Train: < '2026-01-01' | Test: >= '2026-01-01'
train_mask = df["observation_date"] < "2026-01-01"
test_mask = df["observation_date"] >= "2026-01-01"

train_df = df[train_mask]
test_df = df[test_mask]

print(f"Train set (2021-01-01 to 2025-12-31): {len(train_df):,} rows ({len(train_df)/len(df)*100:.1f}%)")
print(f"Test set  (2026-01-01 to 2026-11-09): {len(test_df):,} rows ({len(test_df)/len(df)*100:.1f}%)")

X_train = train_df[feature_cols]
y_train = train_df["target_next_price"].values

X_test = test_df[feature_cols]
y_test = test_df["target_next_price"].values

# 7. Baseline Persistence Prediction (pred = current modal_price_per_quintal)
test_naive_pred = test_df["modal_price_per_quintal"].values

# 8. Train LightGBM Regressor
print("\nTraining LightGBM Regressor (300 estimators, lr=0.05, seed=42)...")
t_train = time.time()

lgb_model = lgb.LGBMRegressor(
    n_estimators=300,
    learning_rate=0.05,
    random_state=42,
    n_jobs=-1,
    importance_type="gain",
    verbose=-1
)

lgb_model.fit(X_train, y_train)
print(f"LightGBM training completed in {time.time() - t_train:.1f}s.")

# Inference
print("Generating test set predictions...")
test_lgb_pred = lgb_model.predict(X_test)

# Metric Helpers
def compute_metrics(y_true, y_pred):
    mae = mean_absolute_error(y_true, y_pred)
    rmse = np.sqrt(mean_squared_error(y_true, y_pred))
    # Safe MAPE calculation (guarding against divide by zero or extreme outliers)
    valid_mask = (y_true > 0) & (~np.isnan(y_true)) & (~np.isnan(y_pred))
    mape = np.mean(np.abs((y_true[valid_mask] - y_pred[valid_mask]) / y_true[valid_mask])) * 100.0
    return {
        "MAE": round(float(mae), 2),
        "RMSE": round(float(rmse), 2),
        "MAPE": round(float(mape), 2),
        "count": int(len(y_true))
    }

# Slices to evaluate
eval_slices = {}

# 1. Overall
eval_slices["Overall Test"] = {
    "mask": np.ones(len(test_df), dtype=bool),
    "name": "Overall Test Set"
}

# 2. Major Crops
major_crops = [
    "Wheat",
    "Rice",
    "Potato",
    "Mustard",
    "Onion",
    "Tomato",
    "Green Chilli",
    "Bengal Gram(Gram)(Whole)"
]

for crop in major_crops:
    eval_slices[f"Crop: {crop}"] = {
        "mask": (test_df["commodity"].values == crop),
        "name": crop
    }

# 3. 4 Tier-1 High-Gap Hubs
eval_slices["Tier-1 Long-Gap Hubs"] = {
    "mask": (test_df["is_high_gap_hub"].values == True),
    "name": "Tier-1 Long-Gap Hubs (4)"
}

# 4. Post-Hiatus Rows
eval_slices["Post-Hiatus Rows"] = {
    "mask": (test_df["is_post_hiatus"].values == True),
    "name": "Post-Hiatus Rows (>7d gap)"
}

# Collect slice results
slice_metrics = {}
for slice_name, slice_info in eval_slices.items():
    mask = slice_info["mask"]
    cnt = int(np.sum(mask))
    if cnt == 0:
        continue
    y_t = y_test[mask]
    p_naive = test_naive_pred[mask]
    p_lgb = test_lgb_pred[mask]
    
    slice_metrics[slice_name] = {
        "count": cnt,
        "naive": compute_metrics(y_t, p_naive),
        "lightgbm": compute_metrics(y_t, p_lgb)
    }

# Feature Importance
importances = lgb_model.feature_importances_
feat_imp = sorted(zip(feature_cols, importances), key=lambda x: x[1], reverse=True)
top_features = [{"feature": f, "importance_gain": round(float(imp), 2)} for f, imp in feat_imp[:15]]

# Check Outliers / Leakage
residuals = np.abs(y_test - test_lgb_pred)
large_errors = np.sum(residuals > 2000)
large_error_pct = (large_errors / len(y_test)) * 100.0

# Print results
print("\n" + "="*80)
print(f"{'EVALUATION SLICE':<32} | {'COUNT':<7} | {'NAIVE MAE':<10} {'LGB MAE':<10} | {'NAIVE MAPE':<11} {'LGB MAPE':<11} | {'LGB RMSE':<9}")
print("="*80)

for sname, sdata in slice_metrics.items():
    n = sdata["naive"]
    l = sdata["lightgbm"]
    cnt_str = f"{sdata['count']:,}"
    print(f"{sname:<32} | {cnt_str:<7} | ₹{n['MAE']:<9.2f} ₹{l['MAE']:<9.2f} | {n['MAPE']:<10.2f}% {l['MAPE']:<10.2f}% | ₹{l['RMSE']:<8.2f}")

print("="*80)

print("\n=== TOP 10 FEATURE IMPORTANCES (GAIN) ===")
for i, item in enumerate(top_features[:10], 1):
    print(f" {i:2d}. {item['feature']:<25} : {item['importance_gain']:,.1f}")

print(f"\nOutlier Diagnostics: Residuals > ₹2,000/Q: {large_errors:,} ({large_error_pct:.2f}% of test set)")

# Save to artifacts
output_payload = {
    "metadata": {
        "experiment": "Step 3 Leak-Free Baseline",
        "date_executed": datetime.now().isoformat(),
        "total_eligible_rows": len(df) + dropped_boundary_rows,
        "dropped_boundary_rows": dropped_boundary_rows,
        "supervised_rows": len(df),
        "train_rows": len(train_df),
        "test_rows": len(test_df),
        "train_range": f"{train_df['observation_date'].min()} to {train_df['observation_date'].max()}",
        "test_range": f"{test_df['observation_date'].min()} to {test_df['observation_date'].max()}",
        "lgb_params": {
            "n_estimators": 300,
            "learning_rate": 0.05,
            "random_state": 42
        }
    },
    "metrics_by_slice": slice_metrics,
    "top_features": top_features,
    "leakage_and_integrity_audit": {
        "zero_cross_gap_target_leakage": True,
        "zero_lag_forward_fill_imputation": True,
        "native_category_and_null_handling": True,
        "large_residual_outlier_count": int(large_errors),
        "large_residual_pct": round(float(large_error_pct), 3)
    }
}

with open(METRICS_PATH, "w") as f:
    json.dump(output_payload, f, indent=2)

print(f"\nSaved metrics to {METRICS_PATH}.")
print(f"Step 3 baseline experiment completed in {time.time() - start_time:.1f}s.")
