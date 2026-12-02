#!/usr/bin/env python3
"""
Step 4 — Exp B2: Full Agro-Climate, Soil Moisture, Monsoon & Production-Belt Weather
Controlled Ablation vs. Exp A and Exp B (t+7 full agro-climate; t+30 pruned cumulative/slow-moving signals)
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
print("=== KISANOS STEP 4 — EXP B2: AGRO-CLIMATE & MONSOON WALK-FORWARD ===")

DATA_PATH = Path("kisan_os_ml_ready.parquet")
AGRO_WEATHER_PATH = Path("artifacts/up_districts_agro_weather_2021_2026.parquet")
EXPA_PATH = Path("artifacts/exp_a_metrics.json")
EXPB_PATH = Path("artifacts/exp_b_metrics.json")
METRICS_PATH = Path("artifacts/exp_b2_metrics.json")
METRICS_PATH.parent.mkdir(parents=True, exist_ok=True)

# 1. Load & Engineer Strictly Causal (D-1) Agro-Climate Features
print(f"Loading enriched agro-weather from {AGRO_WEATHER_PATH}...")
wdf = pd.read_parquet(AGRO_WEATHER_PATH).drop_duplicates(subset=["district", "weather_date"]).copy()
wdf["w_dt"] = pd.to_datetime(wdf["weather_date"])
wdf = wdf.sort_values(["district", "w_dt"]).reset_index(drop=True)

wdf["diurnal_range"] = wdf["temp_max"] - wdf["temp_min"]
wdf["_water_bal_daily"] = wdf["precipitation_sum"] - wdf["et0"]
wdf["_heavy_rain"] = (wdf["precipitation_sum"] > 25.0).astype(float)
wdf.loc[wdf["precipitation_sum"].isna(), "_heavy_rain"] = np.nan
wdf["_heat_stress"] = (wdf["temp_max"] > 40.0).astype(float)
wdf.loc[wdf["temp_max"].isna(), "_heat_stress"] = np.nan
wdf["_cold_stress"] = (wdf["temp_min"] < 6.0).astype(float)
wdf.loc[wdf["temp_min"].isna(), "_cold_stress"] = np.nan

# Consecutive dry_spell_days (< 1mm precipitation)
def calc_dry_spell(prcp_series):
    arr = prcp_series.to_numpy()
    out = np.full(len(arr), np.nan, dtype=float)
    streak = 0
    for idx, val in enumerate(arr):
        if np.isnan(val):
            streak = 0
            out[idx] = np.nan
        elif val < 1.0:
            streak += 1
            out[idx] = float(streak)
        else:
            streak = 0
            out[idx] = 0.0
    return pd.Series(out, index=prcp_series.index)

w_grp = wdf.groupby("district", sort=False)
wdf["rain_7d_sum"] = w_grp["precipitation_sum"].transform(lambda s: s.rolling(7, min_periods=7).sum())
wdf["rain_30d_sum"] = w_grp["precipitation_sum"].transform(lambda s: s.rolling(30, min_periods=30).sum())
wdf["water_balance_7d"] = w_grp["_water_bal_daily"].transform(lambda s: s.rolling(7, min_periods=7).sum())
wdf["water_balance_30d"] = w_grp["_water_bal_daily"].transform(lambda s: s.rolling(30, min_periods=30).sum())
wdf["heavy_rain_days_7d"] = w_grp["_heavy_rain"].transform(lambda s: s.rolling(7, min_periods=7).sum())
wdf["heat_stress_days_7d"] = w_grp["_heat_stress"].transform(lambda s: s.rolling(7, min_periods=7).sum())
wdf["cold_stress_days_7d"] = w_grp["_cold_stress"].transform(lambda s: s.rolling(7, min_periods=7).sum())
wdf["dry_spell_days"] = w_grp["precipitation_sum"].transform(calc_dry_spell)
wdf["soil_moisture_7_to_28cm_7d"] = w_grp["soil_moisture_7_to_28cm"].transform(lambda s: s.rolling(7, min_periods=7).mean())
wdf["vpd_7d_mean"] = w_grp["vpd_max"].transform(lambda s: s.rolling(7, min_periods=7).mean())
wdf["radiation_7d_sum"] = w_grp["shortwave_radiation_sum"].transform(lambda s: s.rolling(7, min_periods=7).sum())

# Prior-year expanding calendar-week anomalies (zero future leakage)
wdf["w_year"] = wdf["w_dt"].dt.year.astype("int32")
wdf["w_week"] = wdf["w_dt"].dt.isocalendar().week.astype("int32")

wk_norms = (
    wdf.groupby(["district", "w_week", "w_year"], as_index=False)[
        ["precipitation_sum", "soil_moisture_7_to_28cm", "vpd_max"]
    ]
    .mean()
    .sort_values(["district", "w_week", "w_year"])
    .reset_index(drop=True)
)
for col, norm_col in [
    ("precipitation_sum", "_norm_prcp"),
    ("soil_moisture_7_to_28cm", "_norm_sm_root"),
    ("vpd_max", "_norm_vpd"),
]:
    wk_norms[norm_col] = wk_norms.groupby(["district", "w_week"], sort=False)[col].transform(
        lambda s: s.expanding().mean().shift(1)
    )

wdf = wdf.merge(
    wk_norms[["district", "w_week", "w_year", "_norm_prcp", "_norm_sm_root", "_norm_vpd"]],
    on=["district", "w_week", "w_year"],
    how="left",
)
wdf["rain_norm_dev"] = wdf["precipitation_sum"] - wdf["_norm_prcp"]
wdf["sm_root_norm_dev"] = wdf["soil_moisture_7_to_28cm"] - wdf["_norm_sm_root"]
wdf["vpd_norm_dev"] = wdf["vpd_max"] - wdf["_norm_vpd"]

# Factor 5: UP Production-Belt Weather Aggregates (daily UP-wide mean across districts)
belt_daily = (
    wdf.groupby("weather_date", as_index=False)[
        ["rain_30d_sum", "soil_moisture_7_to_28cm_7d", "rain_norm_dev"]
    ]
    .mean()
    .rename(
        columns={
            "rain_30d_sum": "prod_belt_rain_30d",
            "soil_moisture_7_to_28cm_7d": "prod_belt_sm_root_7d",
            "rain_norm_dev": "prod_belt_rain_norm_dev",
        }
    )
)
wdf = wdf.merge(belt_daily, on="weather_date", how="left")

# Strict D+1 cutoff: shift weather_date forward +1 day
wdf["join_date"] = (wdf["w_dt"] + pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d")
assert (wdf["weather_date"] < wdf["join_date"]).all(), "LEAKAGE: weather_date must be strictly < join_date!"

agro_t7_cols = [
    "temp_max",
    "temp_min",
    "diurnal_range",
    "precipitation_sum",
    "rain_7d_sum",
    "rain_30d_sum",
    "soil_moisture",
    "et0",
    "water_balance_7d",
    "water_balance_30d",
    "heavy_rain_days_7d",
    "dry_spell_days",
    "heat_stress_days_7d",
    "cold_stress_days_7d",
    "soil_moisture_7_to_28cm_7d",
    "vpd_7d_mean",
    "radiation_7d_sum",
    "rain_norm_dev",
    "sm_root_norm_dev",
    "vpd_norm_dev",
    "prod_belt_rain_30d",
    "prod_belt_sm_root_7d",
    "prod_belt_rain_norm_dev",
]

# Pruned slow-moving / cumulative agro-climate signals for t+30 (no noisy daily temp/diurnal)
agro_t30_cols = [
    "rain_30d_sum",
    "water_balance_30d",
    "soil_moisture_7_to_28cm_7d",
    "dry_spell_days",
    "rain_norm_dev",
    "sm_root_norm_dev",
    "vpd_norm_dev",
    "prod_belt_rain_30d",
    "prod_belt_sm_root_7d",
    "prod_belt_rain_norm_dev",
]

w_join = wdf[["district", "join_date"] + agro_t7_cols].copy()
del wdf, wk_norms, belt_daily

# 2. Load Mandi Data & Build Exp A + Exp B2 Features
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

df = df.merge(
    w_join,
    left_on=["district", "observation_date"],
    right_on=["district", "join_date"],
    how="left",
).drop(columns=["join_date"])
del w_join

agro_coverage_stats = {
    "total_eligible_rows": int(len(df)),
    "matched_rows": int(df["soil_moisture_7_to_28cm_7d"].notna().sum()),
    "matched_pct": round(float(df["soil_moisture_7_to_28cm_7d"].notna().mean() * 100.0), 2),
    "nan_rates_pct": {col: round(float(df[col].isna().mean() * 100.0), 2) for col in agro_t7_cols},
}
print(f"Agro-weather coverage: {agro_coverage_stats['matched_rows']:,}/{len(df):,} ({agro_coverage_stats['matched_pct']}%)")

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
with open(EXPB_PATH, "r") as f:
    expb_results = json.load(f)["results"]

exp_b2_results = {}

for h in [7, 30]:
    t_col = f"target_price_{h}"
    d_col = f"target_date_{h}"
    feature_cols = exp_a_features + (agro_t7_cols if h == 7 else agro_t30_cols)

    print(f"\n================ EXP B2 (AGRO-CLIMATE): HORIZON t+{h} ({len(feature_cols)} features) ================")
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

        m_b2 = compute_metrics(y_va_price, pred_lgb_price, cur_va_price)
        m_a = expa_results[f"horizon_{h}"]["walk_forward_folds"][fname]["lightgbm_huber"]
        m_b = expb_results[f"horizon_{h}"]["walk_forward_folds"][fname]["exp_b"]

        fold_summaries[fname] = {
            "exp_a": m_a,
            "exp_b": m_b,
            "exp_b2": m_b2,
            "train_seconds": round(time.time() - t_m, 1),
        }
        print(
            f"  {fname:<20} | Exp A MAE=₹{m_a['MAE']:<6.2f} WAPE={m_a['WAPE']:<5.2f}% | "
            f"Exp B MAE=₹{m_b['MAE']:<6.2f} WAPE={m_b['WAPE']:<5.2f}% | "
            f"Exp B2 MAE=₹{m_b2['MAE']:<6.2f} RMSE=₹{m_b2['RMSE']:<6.2f} WAPE={m_b2['WAPE']:<5.2f}% Dir={m_b2['DirAcc']:<5.2f}%"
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
                c_b2 = compute_metrics(y_va_price[cmask], pred_lgb_price[cmask], cur_va_price[cmask])
                c_a = expa_results[f"horizon_{h}"]["holdout_2026_major_crops"][crop]["lightgbm_huber"]
                c_b = expb_results[f"horizon_{h}"]["holdout_2026_major_crops"][crop]["exp_b"]
                holdout_crop_metrics[crop] = {"exp_a": c_a, "exp_b": c_b, "exp_b2": c_b2}
                print(
                    f"    Crop {crop:<13} | A=₹{c_a['MAE']:<6.2f} ({c_a['WAPE']:<5.2f}%) | "
                    f"B=₹{c_b['MAE']:<6.2f} ({c_b['WAPE']:<5.2f}%) | "
                    f"B2=₹{c_b2['MAE']:<6.2f} RMSE=₹{c_b2['RMSE']:<7.2f} ({c_b2['WAPE']:<5.2f}%)"
                )

    exp_b2_results[f"horizon_{h}"] = {
        "features": feature_cols,
        "walk_forward_folds": fold_summaries,
        "holdout_2026_major_crops": holdout_crop_metrics,
        "top_15_features_holdout": holdout_top_feats,
    }

payload = {
    "metadata": {
        "experiment": "Step 4 Exp B2 (Full Agro-Climate, Soil Moisture, Monsoon & Production-Belt)",
        "date_executed": datetime.now().isoformat(),
        "agro_weather_coverage": agro_coverage_stats,
    },
    "results": exp_b2_results,
}

with open(METRICS_PATH, "w") as f:
    json.dump(payload, f, indent=2)

print(f"\nSaved Exp B2 metrics to {METRICS_PATH} in {time.time() - start_time:.1f}s.")
