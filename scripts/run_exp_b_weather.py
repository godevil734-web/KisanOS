#!/usr/bin/env python3
"""
Step 4 — Exp B: Strictly D+1-Safe Historical Weather & Anomaly Features (t+7 and t+30)
Log-Return + Huber Loss Walk-Forward Benchmark vs. Exp A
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
print("=== KISANOS STEP 4 — EXP B: D+1-SAFE WEATHER & ANOMALY WALK-FORWARD ===")

DATA_PATH = Path("kisan_os_ml_ready.parquet")
WEATHER_PATH = Path("artifacts/up_districts_weather_2021_2026.parquet")
EXPA_PATH = Path("artifacts/exp_a_metrics.json")
METRICS_PATH = Path("artifacts/exp_b_metrics.json")
METRICS_PATH.parent.mkdir(parents=True, exist_ok=True)

# 1. Load & Engineer Strictly Causal (D-1) Weather Features
print(f"Loading historical ERA5 weather from {WEATHER_PATH}...")
wdf = pd.read_parquet(WEATHER_PATH)
wdf = wdf.drop_duplicates(subset=["district", "weather_date"]).copy()
wdf["w_dt"] = pd.to_datetime(wdf["weather_date"])
wdf = wdf.sort_values(["district", "w_dt"]).reset_index(drop=True)

wdf["diurnal_range"] = wdf["temp_max"] - wdf["temp_min"]

# Rolling rainfall sums strictly up to weather_date
w_grp = wdf.groupby("district", sort=False)
wdf["rain_7d_sum"] = w_grp["precipitation_sum"].transform(lambda s: s.rolling(7, min_periods=7).sum())
wdf["rain_30d_sum"] = w_grp["precipitation_sum"].transform(lambda s: s.rolling(30, min_periods=30).sum())

# Expanding prior-year calendar-week historical norm (zero future leakage)
wdf["w_year"] = wdf["w_dt"].dt.year.astype("int32")
wdf["w_week"] = wdf["w_dt"].dt.isocalendar().week.astype("int32")

wk_norms = (
    wdf.groupby(["district", "w_week", "w_year"], as_index=False)[["temp_max", "precipitation_sum", "soil_moisture"]]
    .mean()
    .sort_values(["district", "w_week", "w_year"])
    .reset_index(drop=True)
)
for col, norm_col in [
    ("temp_max", "_norm_tmax"),
    ("precipitation_sum", "_norm_prcp"),
    ("soil_moisture", "_norm_sm"),
]:
    wk_norms[norm_col] = wk_norms.groupby(["district", "w_week"], sort=False)[col].transform(
        lambda s: s.expanding().mean().shift(1)
    )

wdf = wdf.merge(
    wk_norms[["district", "w_week", "w_year", "_norm_tmax", "_norm_prcp", "_norm_sm"]],
    on=["district", "w_week", "w_year"],
    how="left",
)
wdf["temp_max_norm_dev"] = wdf["temp_max"] - wdf["_norm_tmax"]
wdf["rain_norm_dev"] = wdf["precipitation_sum"] - wdf["_norm_prcp"]
wdf["sm_norm_dev"] = wdf["soil_moisture"] - wdf["_norm_sm"]

# Strict D+1 safety: shift weather_date forward by +1 day so observation_date=D joins weather_date=(D-1)
wdf["join_date"] = (wdf["w_dt"] + pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d")
assert (wdf["weather_date"] < wdf["join_date"]).all(), "LEAKAGE: weather_date must be strictly < join_date!"

weather_feature_cols = [
    "temp_max",
    "temp_min",
    "diurnal_range",
    "precipitation_sum",
    "rain_7d_sum",
    "rain_30d_sum",
    "soil_moisture",
    "et0",
    "temp_max_norm_dev",
    "rain_norm_dev",
    "sm_norm_dev",
]
w_join = wdf[["district", "join_date"] + weather_feature_cols].copy()
print(f"Weather rows ready: {len(w_join):,} across {w_join['district'].nunique()} districts.")
del wdf, wk_norms

# 2. Load Mandi Data & Build Exp A + Exp B Features
print(f"Loading {DATA_PATH}...")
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
df = df[df["ml_train_eligible"] == True].copy()
df = df.sort_values(
    by=["canonical_market", "commodity", "observation_date", "variety", "id"],
    ascending=[True, True, True, True, True],
).reset_index(drop=True)

df["price_spread"] = df["max_price_per_quintal"] - df["min_price_per_quintal"]
df["spread_ratio"] = df["price_spread"] / df["modal_price_per_quintal"].clip(lower=1.0)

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
df = df.merge(
    dist_daily[["district", "commodity", "observation_date", "district_crop_prev_median"]],
    on=["district", "commodity", "observation_date"],
    how="left",
)
del dist_daily

# Left-join D-1 weather (preserving NaN where unavailable)
df = df.merge(
    w_join,
    left_on=["district", "observation_date"],
    right_on=["district", "join_date"],
    how="left",
).drop(columns=["join_date"])
del w_join

weather_coverage_stats = {
    "total_eligible_rows": int(len(df)),
    "matched_weather_rows": int(df["temp_max"].notna().sum()),
    "matched_pct": round(float(df["temp_max"].notna().mean() * 100.0), 2),
    "nan_rates_pct": {col: round(float(df[col].isna().mean() * 100.0), 2) for col in weather_feature_cols},
}
print(f"Weather match rate on eligible rows: {weather_coverage_stats['matched_weather_rows']:,}/{len(df):,} ({weather_coverage_stats['matched_pct']}%)")

date_series = pd.to_datetime(df["observation_date"])
df["month"] = date_series.dt.month.astype("int32")
df["dayofweek"] = date_series.dt.day_of_week.astype("int32")
df["weekofyear"] = date_series.dt.isocalendar().week.astype("int32")

cat_cols = ["canonical_market", "commodity", "variety"]
for col in cat_cols:
    df[col] = df[col].astype("category")

exp_a_features = [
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
feature_cols = exp_a_features + weather_feature_cols

# Within-segment targets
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
    dir_acc = np.mean(np.sign(y_true - current_price) == np.sign(y_pred - current_price)) * 100.0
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

with open(EXPA_PATH, "r") as f:
    expa_results = json.load(f)["results"]

exp_b_results = {}

for h in [7, 30]:
    t_col = f"target_price_{h}"
    d_col = f"target_date_{h}"
    print(f"\n================ EXP B (WEATHER): HORIZON t+{h} ================")
    sub = df[df[t_col].notna()].copy()
    sub["target_log_ret"] = np.log(
        sub[t_col].clip(lower=1.0) / sub["modal_price_per_quintal"].clip(lower=1.0)
    )

    fold_summaries = {}
    holdout_crop_metrics = {}
    holdout_top_feats = []

    for f_info in folds:
        fname = f_info["name"]
        v_start = f_info["val_start"]
        v_end = f_info["val_end"]

        tr_mask = sub[d_col] < v_start
        va_mask = (sub["observation_date"] >= v_start) & (sub["observation_date"] < v_end)

        tr_df = sub[tr_mask]
        va_df = sub[va_mask]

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

        m_b = compute_metrics(y_va_price, pred_lgb_price, cur_va_price)
        m_a = expa_results[f"horizon_{h}"]["walk_forward_folds"][fname]["lightgbm_huber"]

        fold_summaries[fname] = {
            "exp_a": m_a,
            "exp_b": m_b,
            "train_seconds": round(time.time() - t_m, 1),
        }
        print(
            f"  {fname:<20} | Exp A MAE=₹{m_a['MAE']:<6.2f} RMSE=₹{m_a['RMSE']:<6.2f} WAPE={m_a['WAPE']:<5.2f}% Dir={m_a['DirAcc']:<5.2f}% | "
            f"Exp B MAE=₹{m_b['MAE']:<6.2f} RMSE=₹{m_b['RMSE']:<6.2f} WAPE={m_b['WAPE']:<5.2f}% Dir={m_b['DirAcc']:<5.2f}%"
        )

        if "Holdout" in fname:
            importances = model.feature_importances_
            feat_imp = sorted(zip(feature_cols, importances), key=lambda x: x[1], reverse=True)
            holdout_top_feats = [
                {"feature": f, "importance_gain": round(float(imp), 2)} for f, imp in feat_imp[:15]
            ]
            for crop in major_crops:
                cmask = va_df["commodity"].values == crop
                if cmask.sum() == 0:
                    continue
                c_b = compute_metrics(y_va_price[cmask], pred_lgb_price[cmask], cur_va_price[cmask])
                c_a = expa_results[f"horizon_{h}"]["holdout_2026_major_crops"][crop]["lightgbm_huber"]
                holdout_crop_metrics[crop] = {"exp_a": c_a, "exp_b": c_b}
                print(
                    f"    Crop {crop:<13} | Exp A MAE=₹{c_a['MAE']:<6.2f} RMSE=₹{c_a['RMSE']:<7.2f} WAPE={c_a['WAPE']:<5.2f}% | "
                    f"Exp B MAE=₹{c_b['MAE']:<6.2f} RMSE=₹{c_b['RMSE']:<7.2f} WAPE={c_b['WAPE']:<5.2f}%"
                )

    exp_b_results[f"horizon_{h}"] = {
        "walk_forward_folds": fold_summaries,
        "holdout_2026_major_crops": holdout_crop_metrics,
        "top_15_features_holdout": holdout_top_feats,
    }

payload = {
    "metadata": {
        "experiment": "Step 4 Exp B (Exp A + Strictly D-1 Historical Weather & Norm Deviations)",
        "date_executed": datetime.now().isoformat(),
        "weather_coverage": weather_coverage_stats,
        "features": feature_cols,
    },
    "results": exp_b_results,
}

with open(METRICS_PATH, "w") as f:
    json.dump(payload, f, indent=2)

print(f"\nSaved Exp B metrics to {METRICS_PATH} in {time.time() - start_time:.1f}s.")
