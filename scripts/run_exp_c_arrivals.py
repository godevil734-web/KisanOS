#!/usr/bin/env python3
"""
Step 4 — Exp C: Genuine Mandi Arrivals Walk-Forward Ablation (t+7 and t+30)
Compares Exp A vs. Exp B2 vs. Exp C overall and on Arrival-Observed (Tier 2) subsets.
Strictly enforces arrival_date <= observation_date - 1 (zero same-day/future leakage) and strict NA policy.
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
print("=== KISANOS STEP 4 — EXP C: GENUINE MANDI ARRIVALS WALK-FORWARD ===")

DATA_PATH = Path("kisan_os_ml_ready.parquet")
AGRO_WEATHER_PATH = Path("artifacts/up_districts_agro_weather_2021_2026.parquet")
ARRIVALS_PATH = Path("artifacts/up_mandi_arrivals_primary.parquet")
EXPA_PATH = Path("artifacts/exp_a_metrics.json")
EXPB2_PATH = Path("artifacts/exp_b2_metrics.json")
METRICS_PATH = Path("artifacts/exp_c_metrics.json")
METRICS_PATH.parent.mkdir(parents=True, exist_ok=True)

# 1. Load & Engineer Exp B2 Agro-Weather (D-1 safe)
print("Loading agro-weather cache...")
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

belt_daily = (
    wdf.groupby("weather_date", as_index=False)[
        ["rain_30d_sum", "soil_moisture_7_to_28cm_7d", "rain_norm_dev"]
    ]
    .mean()
    .rename(columns={
        "rain_30d_sum": "prod_belt_rain_30d",
        "soil_moisture_7_to_28cm_7d": "prod_belt_sm_root_7d",
        "rain_norm_dev": "prod_belt_rain_norm_dev",
    })
)
wdf = wdf.merge(belt_daily, on="weather_date", how="left")
wdf["join_date"] = (wdf["w_dt"] + pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d")

agro_t7_cols = [
    "temp_max", "temp_min", "diurnal_range", "precipitation_sum", "rain_7d_sum", "rain_30d_sum",
    "soil_moisture", "et0", "water_balance_7d", "water_balance_30d", "heavy_rain_days_7d",
    "dry_spell_days", "heat_stress_days_7d", "cold_stress_days_7d", "soil_moisture_7_to_28cm_7d",
    "vpd_7d_mean", "radiation_7d_sum", "rain_norm_dev", "sm_root_norm_dev", "vpd_norm_dev",
    "prod_belt_rain_30d", "prod_belt_sm_root_7d", "prod_belt_rain_norm_dev",
]
agro_t30_cols = [
    "rain_30d_sum", "water_balance_30d", "soil_moisture_7_to_28cm_7d", "dry_spell_days",
    "rain_norm_dev", "sm_root_norm_dev", "vpd_norm_dev",
    "prod_belt_rain_30d", "prod_belt_sm_root_7d", "prod_belt_rain_norm_dev",
]
w_join = wdf[["district", "join_date"] + agro_t7_cols].copy()
del wdf, wk_norms, belt_daily

# 2. Load Mandi Data & Merge Arrivals
print(f"Loading {DATA_PATH}...")
columns_to_load = [
    "id", "district", "canonical_market", "commodity", "variety", "observation_date",
    "modal_price_per_quintal", "min_price_per_quintal", "max_price_per_quintal",
    "days_since_last_obs", "is_post_hiatus", "gap_segment_id", "is_high_gap_hub",
    "ml_train_eligible", "lag_7", "lag_14", "lag_30",
    "rolling_mean_7", "rolling_mean_14", "rolling_mean_30",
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

# Load primary-only genuine arrivals (source_priority == 1) & engineer strictly backward-looking (as-of) features
print(f"Loading primary UP mandi arrivals from {ARRIVALS_PATH}...")
adf = pd.read_parquet(ARRIVALS_PATH)
adf = adf[adf["source_name"] == "agmarknet_dmi_primary"].copy()
adf["rep_dt"] = pd.to_datetime(adf["observation_date"])

# Split Weekly (-08/-15/-23/month-end) vs Monthly (-01) so mixed granularities never contaminate each other
is_monthly = adf["observation_date"].str.endswith("-01")
wk_df = adf.loc[~is_monthly, ["canonical_market", "commodity", "rep_dt", "arrival_quantity_tonnes"]].copy()
mo_df = adf.loc[is_monthly, ["canonical_market", "commodity", "rep_dt", "arrival_quantity_tonnes"]].copy()
del adf

# Weekly reports are complete on rep_dt, so safe starting rep_dt + 1 day (strictly backward-looking)
wk_df["avail_dt"] = wk_df["rep_dt"] + pd.Timedelta(days=1)
wk_df = wk_df.drop_duplicates(subset=["canonical_market", "commodity", "avail_dt"]).sort_values(
    ["canonical_market", "commodity", "avail_dt"]
).reset_index(drop=True)

wk_g = wk_df.set_index("avail_dt").groupby(["canonical_market", "commodity"], sort=False)["arrival_quantity_tonnes"]
wk_df["arrival_roll_7d"] = wk_g.rolling("7D", min_periods=1).sum().to_numpy()
wk_df["arrival_roll_14d"] = wk_g.rolling("14D", min_periods=1).sum().to_numpy()
wk_df["arrival_roll_30d"] = wk_g.rolling("30D", min_periods=1).sum().to_numpy()
wk_df["arrival_last_weekly"] = wk_df["arrival_quantity_tonnes"]
wk_df["arrival_lag_2w"] = wk_df.groupby(["canonical_market", "commodity"], sort=False)["arrival_quantity_tonnes"].shift(1)
wk_df["arrival_shock_ratio"] = wk_df["arrival_roll_7d"] / (wk_df["arrival_roll_30d"] / 4.0).clip(lower=0.1)

# Monthly reports cover full calendar month; safe only after month-end (month_end + 1 day)
mo_df["avail_dt"] = mo_df["rep_dt"] + pd.offsets.MonthEnd(0) + pd.Timedelta(days=1)
mo_df = mo_df.drop_duplicates(subset=["canonical_market", "commodity", "avail_dt"]).sort_values(
    ["canonical_market", "commodity", "avail_dt"]
).reset_index(drop=True)
mo_df = mo_df.rename(columns={"arrival_quantity_tonnes": "arrival_prev_month_tonnes"})

# Perform strictly backward-looking merge_asof on obs_dt (sorted globally by avail_dt / obs_dt)
df["obs_dt"] = pd.to_datetime(df["observation_date"])
df["_orig_idx"] = np.arange(len(df))
df = df.sort_values("obs_dt").reset_index(drop=True)

wk_merge_cols = [
    "canonical_market", "commodity", "avail_dt",
    "arrival_last_weekly", "arrival_lag_2w", "arrival_roll_7d",
    "arrival_roll_14d", "arrival_roll_30d", "arrival_shock_ratio",
]
df = pd.merge_asof(
    df,
    wk_df[wk_merge_cols].sort_values("avail_dt"),
    left_on="obs_dt",
    right_on="avail_dt",
    by=["canonical_market", "commodity"],
    direction="backward",
    tolerance=pd.Timedelta(days=10),
)
assert (df.loc[df["avail_dt"].notna(), "avail_dt"] <= df.loc[df["avail_dt"].notna(), "obs_dt"]).all(), "Weekly arrival leakage detected!"
df.drop(columns=["avail_dt"], inplace=True)

df = pd.merge_asof(
    df,
    mo_df[["canonical_market", "commodity", "avail_dt", "arrival_prev_month_tonnes"]].sort_values("avail_dt"),
    left_on="obs_dt",
    right_on="avail_dt",
    by=["canonical_market", "commodity"],
    direction="backward",
    tolerance=pd.Timedelta(days=45),
)
assert (df.loc[df["avail_dt"].notna(), "avail_dt"] <= df.loc[df["avail_dt"].notna(), "obs_dt"]).all(), "Monthly arrival leakage detected!"
df.drop(columns=["avail_dt", "obs_dt"], inplace=True)

# Restore canonical segment ordering
df = df.sort_values("_orig_idx").drop(columns=["_orig_idx"]).reset_index(drop=True)
del wk_df, mo_df

arrival_cols = [
    "arrival_last_weekly",
    "arrival_lag_2w",
    "arrival_roll_7d",
    "arrival_roll_14d",
    "arrival_roll_30d",
    "arrival_shock_ratio",
    "arrival_prev_month_tonnes",
]

any_arr = df[arrival_cols].notna().any(axis=1)
arr_coverage = {
    "total_eligible_rows": int(len(df)),
    "weekly_last_non_null": int(df["arrival_last_weekly"].notna().sum()),
    "weekly_last_pct": round(float(df["arrival_last_weekly"].notna().mean() * 100.0), 2),
    "any_arrival_non_null": int(any_arr.sum()),
    "any_arrival_pct": round(float(any_arr.mean() * 100.0), 2),
    "by_year_non_null_pct": {
        yr: round(float(grp["any_arr"].mean() * 100.0), 2)
        for yr, grp in df.assign(any_arr=any_arr).groupby(df["observation_date"].str[:4])
    },
    "wheat_non_null_pct": round(float(any_arr[df["commodity"] == "Wheat"].mean() * 100.0), 2),
}
print(
    f"Leak-free arrival coverage: weekly={arr_coverage['weekly_last_non_null']:,}/{len(df):,} ({arr_coverage['weekly_last_pct']}%) | "
    f"any(weekly/monthly)={arr_coverage['any_arrival_non_null']:,} ({arr_coverage['any_arrival_pct']}%) | Wheat={arr_coverage['wheat_non_null_pct']}%"
)

date_series = pd.to_datetime(df["observation_date"])
df["month"] = date_series.dt.month.astype("int32")
df["dayofweek"] = date_series.dt.day_of_week.astype("int32")
df["weekofyear"] = date_series.dt.isocalendar().week.astype("int32")

cat_cols = ["canonical_market", "commodity", "variety"]
for col in cat_cols:
    df[col] = df[col].astype("category")

exp_a_features = [
    "modal_price_per_quintal", "min_price_per_quintal", "max_price_per_quintal",
    "price_spread", "spread_ratio", "district_crop_prev_median",
    "lag_7", "lag_14", "lag_30", "rolling_mean_7", "rolling_mean_14", "rolling_mean_30",
    "days_since_last_obs", "is_post_hiatus", "is_high_gap_hub",
    "month", "dayofweek", "weekofyear", "canonical_market", "commodity", "variety",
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
    mape = np.mean(np.abs((y_true[valid_mask] - y_pred[valid_mask]) / y_true[valid_mask])) * 100.0
    wape = (np.sum(np.abs(y_true[valid_mask] - y_pred[valid_mask])) / np.sum(np.abs(y_true[valid_mask]))) * 100.0
    dir_acc = np.mean(np.sign(y_true - current_price) == np.sign(y_pred - current_price)) * 100.0
    return {
        "MAE": round(float(mae), 2),
        "RMSE": round(float(rmse), 2),
        "MAPE": round(float(mape), 2),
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
with open(EXPB2_PATH, "r") as f:
    expb2_results = json.load(f)["results"]

exp_c_results = {}

for h in [7, 30]:
    t_col = f"target_price_{h}"
    d_col = f"target_date_{h}"
    b2_feats = exp_a_features + (agro_t7_cols if h == 7 else agro_t30_cols)
    feature_cols = b2_feats + arrival_cols

    print(f"\n================ EXP C (ARRIVALS): HORIZON t+{h} ({len(feature_cols)} features) ================")
    sub = df[df[t_col].notna()].copy()
    sub["target_log_ret"] = np.log(
        sub[t_col].clip(lower=1.0) / sub["modal_price_per_quintal"].clip(lower=1.0)
    )

    fold_summaries = {}
    tier2_arrival_subset = {}
    holdout_crop_metrics = {}
    fold3_top_feats = []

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
        model_c = lgb.LGBMRegressor(
            objective="huber", n_estimators=300, learning_rate=0.05,
            random_state=42, n_jobs=-1, importance_type="gain", verbose=-1,
        )
        model_c.fit(X_tr, y_tr)
        pred_c = cur_va_price * np.exp(model_c.predict(X_va))

        m_c = compute_metrics(y_va_price, pred_c, cur_va_price)
        m_a = expa_results[f"horizon_{h}"]["walk_forward_folds"][fname]["lightgbm_huber"]
        m_b2 = expb2_results[f"horizon_{h}"]["walk_forward_folds"][fname]["exp_b2"]

        model_b2_fold = lgb.LGBMRegressor(
            objective="huber", n_estimators=300, learning_rate=0.05,
            random_state=42, n_jobs=-1, importance_type="gain", verbose=-1,
        )
        model_b2_fold.fit(tr_df[b2_feats], y_tr)
        pred_b2_full = cur_va_price * np.exp(model_b2_fold.predict(va_df[b2_feats]))
        m_b2_full = compute_metrics(y_va_price, pred_b2_full, cur_va_price)

        fold_summaries[fname] = {
            "exp_a": m_a,
            "exp_b2": m_b2_full,
            "exp_b2_locked": m_b2,
            "exp_c": m_c,
            "train_seconds": round(time.time() - t_m, 1),
        }
        print(
            f"  {fname:<20} | B2 MAE=₹{m_b2_full['MAE']:<6.2f} RMSE=₹{m_b2_full['RMSE']:<6.2f} MAPE={m_b2_full['MAPE']:<5.2f}% | "
            f"C MAE=₹{m_c['MAE']:<6.2f} RMSE=₹{m_c['RMSE']:<6.2f} MAPE={m_c['MAPE']:<5.2f}% Dir={m_c['DirAcc']:<5.2f}%"
        )

        # Tier 2 subset: rows where weekly arrival is observed
        arr_mask = va_df["arrival_last_weekly"].notna().values
        if arr_mask.sum() > 0:
            m_b2_tier2 = compute_metrics(y_va_price[arr_mask], pred_b2_full[arr_mask], cur_va_price[arr_mask])
            m_c_tier2 = compute_metrics(y_va_price[arr_mask], pred_c[arr_mask], cur_va_price[arr_mask])
            tier2_arrival_subset[fname] = {
                "count": int(arr_mask.sum()),
                "exp_b2_on_tier2": m_b2_tier2,
                "exp_c_on_tier2": m_c_tier2,
            }
            print(
                f"    [Tier-2 Weekly Arrival Subset n={arr_mask.sum():,}] "
                f"B2 MAE=₹{m_b2_tier2['MAE']:.2f} RMSE=₹{m_b2_tier2['RMSE']:.2f} MAPE={m_b2_tier2['MAPE']:.2f}% | "
                f"C MAE=₹{m_c_tier2['MAE']:.2f} RMSE=₹{m_c_tier2['RMSE']:.2f} MAPE={m_c_tier2['MAPE']:.2f}%"
            )

        if fname == "Fold 3 (2025 Full)":
            importances = model_c.feature_importances_
            feat_imp = sorted(zip(feature_cols, importances), key=lambda x: x[1], reverse=True)
            fold3_top_feats = [
                {"feature": f, "importance_gain": round(float(imp), 2)} for f, imp in feat_imp
            ]

        if "Holdout" in fname:
            for crop in major_crops:
                cmask = va_df["commodity"].values == crop
                if cmask.sum() == 0:
                    continue
                holdout_crop_metrics[crop] = {
                    "exp_a": expa_results[f"horizon_{h}"]["holdout_2026_major_crops"][crop]["lightgbm_huber"],
                    "exp_b2": expb2_results[f"horizon_{h}"]["holdout_2026_major_crops"][crop]["exp_b2"],
                    "exp_c": compute_metrics(y_va_price[cmask], pred_c[cmask], cur_va_price[cmask]),
                }

    exp_c_results[f"horizon_{h}"] = {
        "walk_forward_folds": fold_summaries,
        "tier2_arrival_observed_subset": tier2_arrival_subset,
        "holdout_2026_major_crops": holdout_crop_metrics,
        "feature_importances_fold3": fold3_top_feats,
    }

payload = {
    "metadata": {
        "experiment": "Step 4 Exp C (Genuine Mandi Arrivals Walk-Forward Ablation)",
        "date_executed": datetime.now().isoformat(),
        "arrival_coverage": arr_coverage,
    },
    "results": exp_c_results,
}

with open(METRICS_PATH, "w") as f:
    json.dump(payload, f, indent=2)

print(f"\nSaved Exp C metrics to {METRICS_PATH} in {time.time() - start_time:.1f}s.")
