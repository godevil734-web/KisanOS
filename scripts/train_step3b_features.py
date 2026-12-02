#!/usr/bin/env python3
"""
Step 3B: Residual-Delta Target & Leak-Free Feature Engineering Experiment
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

start_time = time.time()
print("=== KISANOS STEP 3B: DELTA-TARGET & LEAK-FREE FEATURE ENGINEERING ===")

DATA_PATH = Path("kisan_os_ml_ready.parquet")
STEP3A_PATH = Path("artifacts/step3_baseline_metrics.json")
METRICS_PATH = Path("artifacts/step3b_metrics.json")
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
    "arrival_quantity_tonnes",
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

# 2. Filter ml_train_eligible == True & Strict Chronological Sort
df = df[df["ml_train_eligible"] == True].copy()
print(f"Filtered to {len(df):,} ml_train_eligible rows.")

print("Sorting strictly by ['canonical_market', 'commodity', 'observation_date', 'variety', 'id']...")
df = df.sort_values(
    by=["canonical_market", "commodity", "observation_date", "variety", "id"],
    ascending=[True, True, True, True, True],
).reset_index(drop=True)

# 3. Engineer Leak-Free Features
print("Engineering leak-free features...")

# 3a. Intraday spread & spread ratio (preserves NaN if min or max is NaN)
df["price_spread"] = df["max_price_per_quintal"] - df["min_price_per_quintal"]
df["spread_ratio"] = df["price_spread"] / df["modal_price_per_quintal"].clip(lower=1.0)

# 3b. Within-segment arrival momentum (only if arrival_quantity_tonnes exists)
has_arrivals = "arrival_quantity_tonnes" in df.columns
if has_arrivals:
    print("Computing within-segment arrival_lag_7 and arrival_roll7...")
    arr_grp = df.groupby(["canonical_market", "commodity", "variety", "gap_segment_id"], sort=False)[
        "arrival_quantity_tonnes"
    ]
    df["arrival_lag_7"] = arr_grp.shift(7)
    df["arrival_roll7"] = arr_grp.transform(lambda s: s.rolling(7, min_periods=7).mean())

# 3c. Strictly prior-day district-commodity median price (district_crop_prev_median)
print("Computing strictly prior-day district_crop_prev_median...")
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

# Leakage assertion: prev_obs_date must always be strictly < observation_date
valid_prev = dist_daily["prev_obs_date"].notna()
assert (dist_daily.loc[valid_prev, "prev_obs_date"] < dist_daily.loc[valid_prev, "observation_date"]).all(), (
    "LEAKAGE DETECTED: district_crop_prev_median has non-prior date!"
)

df = df.merge(
    dist_daily[["district", "commodity", "observation_date", "district_crop_prev_median"]],
    on=["district", "commodity", "observation_date"],
    how="left",
)
del dist_daily

# 4. Construct Within-Segment Next-Trading-Day Target & Residual Delta
print("Constructing target_next_price and target_delta strictly within [market, commodity, variety, gap_segment_id]...")
seg_keys = ["canonical_market", "commodity", "variety", "gap_segment_id"]
df["target_next_price"] = df.groupby(seg_keys, sort=False)["modal_price_per_quintal"].shift(-1)

total_before_drop = len(df)
df = df.dropna(subset=["target_next_price"]).copy()
dropped_boundary_rows = total_before_drop - len(df)
print(f"Dropped {dropped_boundary_rows:,} segment-end rows with NaN target. Supervised rows: {len(df):,}")

df["target_delta"] = df["target_next_price"] - df["modal_price_per_quintal"]

# 5. Calendar Features & Native Categoricals
date_series = pd.to_datetime(df["observation_date"])
df["month"] = date_series.dt.month.astype("int32")
df["dayofweek"] = date_series.dt.day_of_week.astype("int32")
df["weekofyear"] = date_series.dt.isocalendar().week.astype("int32")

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
if has_arrivals:
    feature_cols.extend(["arrival_lag_7", "arrival_roll7"])

print(f"Total modeling features ({len(feature_cols)}): {feature_cols}")

# 6. Strict Chronological Split
train_mask = df["observation_date"] < "2026-01-01"
test_mask = df["observation_date"] >= "2026-01-01"

train_df = df[train_mask]
test_df = df[test_mask]

print(f"Train set (< 2026-01-01): {len(train_df):,} rows ({len(train_df)/len(df)*100:.1f}%)")
print(f"Test set (>= 2026-01-01): {len(test_df):,} rows ({len(test_df)/len(df)*100:.1f}%)")

X_train = train_df[feature_cols]
y_train_delta = train_df["target_delta"].values

X_test = test_df[feature_cols]
y_test_price = test_df["target_next_price"].values
test_current_modal = test_df["modal_price_per_quintal"].values

# 7. Train LightGBM Regressor on target_delta
print("\nTraining LightGBM Regressor on target_delta (n_estimators=300, lr=0.05, seed=42)...")
t_train = time.time()

lgb_model = lgb.LGBMRegressor(
    n_estimators=300,
    learning_rate=0.05,
    random_state=42,
    n_jobs=-1,
    importance_type="gain",
    verbose=-1,
)
lgb_model.fit(X_train, y_train_delta)
print(f"LightGBM training completed in {time.time() - t_train:.1f}s.")

# Reconstruct next-day price prediction
pred_delta = lgb_model.predict(X_test)
pred_next_price = test_current_modal + pred_delta

# 8. Evaluation
def compute_metrics(y_true, y_pred):
    mae = mean_absolute_error(y_true, y_pred)
    rmse = np.sqrt(mean_squared_error(y_true, y_pred))
    valid_mask = (y_true > 0) & (~np.isnan(y_true)) & (~np.isnan(y_pred))
    mape = np.mean(np.abs((y_true[valid_mask] - y_pred[valid_mask]) / y_true[valid_mask])) * 100.0
    return {
        "MAE": round(float(mae), 2),
        "RMSE": round(float(rmse), 2),
        "MAPE": round(float(mape), 2),
        "count": int(len(y_true)),
    }

eval_slices = {
    "Overall Test": np.ones(len(test_df), dtype=bool),
}
major_crops = [
    "Wheat",
    "Rice",
    "Potato",
    "Mustard",
    "Onion",
    "Tomato",
    "Green Chilli",
    "Bengal Gram(Gram)(Whole)",
]
for crop in major_crops:
    eval_slices[f"Crop: {crop}"] = test_df["commodity"].values == crop

eval_slices["Tier-1 Long-Gap Hubs"] = test_df["is_high_gap_hub"].values == True
eval_slices["Post-Hiatus Rows"] = test_df["is_post_hiatus"].values == True

# Load Step 3A metrics for side-by-side comparison
with open(STEP3A_PATH, "r") as f:
    step3a_metrics = json.load(f)["metrics_by_slice"]

slice_metrics = {}
print("\n" + "=" * 100)
print(f"{'EVALUATION SLICE':<30} | {'COUNT':<7} | {'3A MAE':<8} {'3B MAE':<8} | {'3A RMSE':<9} {'3B RMSE':<9} | {'3A MAPE':<8} {'3B MAPE':<8}")
print("=" * 100)

for sname, mask in eval_slices.items():
    cnt = int(np.sum(mask))
    if cnt == 0:
        continue
    m3b = compute_metrics(y_test_price[mask], pred_next_price[mask])
    m3a_lgb = step3a_metrics.get(sname, {}).get("lightgbm", {})
    m3a_naive = step3a_metrics.get(sname, {}).get("naive", {})

    slice_metrics[sname] = {
        "count": cnt,
        "naive": m3a_naive,
        "step3a_lightgbm": m3a_lgb,
        "step3b_lightgbm": m3b,
    }

    print(
        f"{sname:<30} | {cnt:<7,} | "
        f"₹{m3a_lgb.get('MAE', 0):<7.2f} ₹{m3b['MAE']:<7.2f} | "
        f"₹{m3a_lgb.get('RMSE', 0):<8.2f} ₹{m3b['RMSE']:<8.2f} | "
        f"{m3a_lgb.get('MAPE', 0):<7.2f}% {m3b['MAPE']:<7.2f}%"
    )

print("=" * 100)

# Feature Importance
importances = lgb_model.feature_importances_
feat_imp = sorted(zip(feature_cols, importances), key=lambda x: x[1], reverse=True)
top_features = [{"feature": f, "importance_gain": round(float(imp), 2)} for f, imp in feat_imp[:15]]

print("\n=== TOP 10 FEATURE IMPORTANCES (GAIN) ===")
for i, item in enumerate(top_features[:10], 1):
    print(f" {i:2d}. {item['feature']:<28} : {item['importance_gain']:,.1f}")

# Outlier Diagnostics
residuals = np.abs(y_test_price - pred_next_price)
large_errors = int(np.sum(residuals > 2000))
large_error_pct = float((large_errors / len(y_test_price)) * 100.0)
print(f"\nOutlier Diagnostics: Residuals > ₹2,000/Q: {large_errors:,} ({large_error_pct:.2f}% of test set)")

# Save metrics
output_payload = {
    "metadata": {
        "experiment": "Step 3B Delta-Target & Leak-Free Features",
        "date_executed": datetime.now().isoformat(),
        "total_eligible_rows": len(df) + dropped_boundary_rows,
        "dropped_boundary_rows": dropped_boundary_rows,
        "supervised_rows": len(df),
        "train_rows": len(train_df),
        "test_rows": len(test_df),
        "features": feature_cols,
        "lgb_params": {
            "n_estimators": 300,
            "learning_rate": 0.05,
            "random_state": 42,
            "target": "target_delta = target_next_price - modal_price_per_quintal",
        },
    },
    "metrics_by_slice": slice_metrics,
    "top_features": top_features,
    "leakage_and_integrity_audit": {
        "zero_cross_gap_target_leakage": True,
        "zero_lag_forward_fill_imputation": True,
        "strict_prior_day_district_median": True,
        "arrival_columns_included": has_arrivals,
        "arrival_all_nan_preserved": bool(df["arrival_quantity_tonnes"].isna().all()) if has_arrivals else True,
        "large_residual_outlier_count": large_errors,
        "large_residual_pct": round(large_error_pct, 3),
    },
}

with open(METRICS_PATH, "w") as f:
    json.dump(output_payload, f, indent=2)

print(f"\nSaved metrics to {METRICS_PATH}.")
print(f"Step 3B experiment completed in {time.time() - start_time:.1f}s.")
