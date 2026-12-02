#!/usr/bin/env python3
"""
artifacts/models/feature_pipeline.py
Production Exp C Feature Builder & Inference Pipeline for Kisan OS.

Enforces:
  - Primary arrivals only (source_priority == 1, artifacts/up_mandi_arrivals_primary.parquet)
  - Strictly backward-looking (avail_dt <= obs_dt) merge_asof windows
  - Strict NaN preservation (never zero-fill missing arrivals)
"""

import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_PATH = ROOT_DIR / "kisan_os_ml_ready.parquet"
AGRO_WEATHER_PATH = ROOT_DIR / "artifacts" / "up_districts_agro_weather_2021_2026.parquet"
ARRIVALS_PATH = ROOT_DIR / "artifacts" / "up_mandi_arrivals_primary.parquet"
MODEL_T7_PATH = ROOT_DIR / "artifacts" / "models" / "kisan_os_t7.joblib"
MODEL_T30_PATH = ROOT_DIR / "artifacts" / "models" / "kisan_os_t30.joblib"
BEST_MODEL_PATH = ROOT_DIR / "artifacts" / "kisan_os_best_model.joblib"
MONTHLY_PRICES_PATH = ROOT_DIR / "artifacts" / "up_monthly_prices_2026.parquet"

UPAG_FEATURE_COLS = [
    "official_msp",
    "price_to_msp_ratio",
    "district_prev_year_production",
    "district_prev_year_yield",
    "is_sowing_month",
    "is_harvest_month",
    "normalized_arrival_per_market",
]

ARRIVAL_COMMODITY_MIRRORS = {
    "Paddy(Dhan)(Common)": ["Paddy(Common)"],
    "Paddy(Common)": ["Paddy(Dhan)(Common)"],
    "Lentil (Masur)(Whole)": ["Lentil(Masur)(Whole)"],
    "Lentil(Masur)(Whole)": ["Lentil (Masur)(Whole)"],
    "Arhar (Tur/Red Gram)(Whole)": ["Red gram/Arhar/Tur(whole)"],
    "Red gram/Arhar/Tur(whole)": ["Arhar (Tur/Red Gram)(Whole)"],
}

EXP_A_FEATURES = [
    "modal_price_per_quintal", "min_price_per_quintal", "max_price_per_quintal",
    "price_spread", "spread_ratio", "district_crop_prev_median",
    "lag_7", "lag_14", "lag_30", "rolling_mean_7", "rolling_mean_14", "rolling_mean_30",
    "days_since_last_obs", "is_post_hiatus", "is_high_gap_hub",
    "month", "dayofweek", "weekofyear", "canonical_market", "commodity", "variety",
]

AGRO_T7_COLS = [
    "temp_max", "temp_min", "diurnal_range", "precipitation_sum", "rain_7d_sum", "rain_30d_sum",
    "soil_moisture", "et0", "water_balance_7d", "water_balance_30d", "heavy_rain_days_7d",
    "dry_spell_days", "heat_stress_days_7d", "cold_stress_days_7d", "soil_moisture_7_to_28cm_7d",
    "vpd_7d_mean", "radiation_7d_sum", "rain_norm_dev", "sm_root_norm_dev", "vpd_norm_dev",
    "prod_belt_rain_30d", "prod_belt_sm_root_7d", "prod_belt_rain_norm_dev",
]

AGRO_T30_COLS = [
    "rain_30d_sum", "water_balance_30d", "soil_moisture_7_to_28cm_7d", "dry_spell_days",
    "rain_norm_dev", "sm_root_norm_dev", "vpd_norm_dev",
    "prod_belt_rain_30d", "prod_belt_sm_root_7d", "prod_belt_rain_norm_dev",
]

ARRIVAL_COLS = [
    "arrival_last_weekly",
    "arrival_lag_2w",
    "arrival_roll_7d",
    "arrival_roll_14d",
    "arrival_roll_30d",
    "arrival_shock_ratio",
    "arrival_prev_month_tonnes",
]

EXP_C_T7_FEATURES = EXP_A_FEATURES + AGRO_T7_COLS + ARRIVAL_COLS
EXP_C_T30_FEATURES = EXP_A_FEATURES + AGRO_T30_COLS + ARRIVAL_COLS


def _calc_dry_spell(prcp_series: pd.Series) -> pd.Series:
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


def build_agro_weather_table(weather_path: Path = AGRO_WEATHER_PATH) -> pd.DataFrame:
    wdf = pd.read_parquet(weather_path).drop_duplicates(subset=["district", "weather_date"]).copy()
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

    w_grp = wdf.groupby("district", sort=False)
    wdf["rain_7d_sum"] = w_grp["precipitation_sum"].transform(lambda s: s.rolling(7, min_periods=7).sum())
    wdf["rain_30d_sum"] = w_grp["precipitation_sum"].transform(lambda s: s.rolling(30, min_periods=30).sum())
    wdf["water_balance_7d"] = w_grp["_water_bal_daily"].transform(lambda s: s.rolling(7, min_periods=7).sum())
    wdf["water_balance_30d"] = w_grp["_water_bal_daily"].transform(lambda s: s.rolling(30, min_periods=30).sum())
    wdf["heavy_rain_days_7d"] = w_grp["_heavy_rain"].transform(lambda s: s.rolling(7, min_periods=7).sum())
    wdf["heat_stress_days_7d"] = w_grp["_heat_stress"].transform(lambda s: s.rolling(7, min_periods=7).sum())
    wdf["cold_stress_days_7d"] = w_grp["_cold_stress"].transform(lambda s: s.rolling(7, min_periods=7).sum())
    wdf["dry_spell_days"] = w_grp["precipitation_sum"].transform(_calc_dry_spell)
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
    return wdf[["district", "join_date"] + AGRO_T7_COLS].copy()


def _expand_arrival_commodity_aliases(adf: pd.DataFrame) -> pd.DataFrame:
    """Mirror canonical Agmarknet spelling variants symmetrically without overwriting native rows."""
    if adf.empty or "commodity" not in adf.columns:
        return adf
    mirror_frames = [adf]
    for src_crop, target_crops in ARRIVAL_COMMODITY_MIRRORS.items():
        src_sub = adf[adf["commodity"] == src_crop]
        if src_sub.empty:
            continue
        for tc in target_crops:
            c_sub = src_sub.copy()
            c_sub["commodity"] = tc
            mirror_frames.append(c_sub)
    if len(mirror_frames) == 1:
        return adf
    return (
        pd.concat(mirror_frames, ignore_index=True)
        .drop_duplicates(subset=["observation_date", "canonical_market", "commodity"], keep="first")
        .reset_index(drop=True)
    )


def build_arrival_tables(arrivals_path: Path = ARRIVALS_PATH) -> tuple[pd.DataFrame, pd.DataFrame]:
    adf = pd.read_parquet(arrivals_path)
    adf = adf[adf["source_name"] == "agmarknet_dmi_primary"].copy()
    adf = _expand_arrival_commodity_aliases(adf)
    adf["rep_dt"] = pd.to_datetime(adf["observation_date"])

    is_monthly = adf["observation_date"].str.endswith("-01")
    wk_df = adf.loc[~is_monthly, ["canonical_market", "commodity", "rep_dt", "arrival_quantity_tonnes"]].copy()
    mo_df = adf.loc[is_monthly, ["canonical_market", "commodity", "rep_dt", "arrival_quantity_tonnes"]].copy()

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

    mo_df["avail_dt"] = mo_df["rep_dt"] + pd.offsets.MonthEnd(0) + pd.Timedelta(days=1)
    mo_df = mo_df.drop_duplicates(subset=["canonical_market", "commodity", "avail_dt"]).sort_values(
        ["canonical_market", "commodity", "avail_dt"]
    ).reset_index(drop=True)
    mo_df = mo_df.rename(columns={"arrival_quantity_tonnes": "arrival_prev_month_tonnes"})
    return wk_df, mo_df


def attach_leak_free_arrivals(df: pd.DataFrame, wk_df: pd.DataFrame, mo_df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["obs_dt"] = pd.to_datetime(out["observation_date"])
    out["_orig_idx"] = np.arange(len(out))
    out = out.sort_values("obs_dt").reset_index(drop=True)

    wk_merge_cols = [
        "canonical_market", "commodity", "avail_dt",
        "arrival_last_weekly", "arrival_lag_2w", "arrival_roll_7d",
        "arrival_roll_14d", "arrival_roll_30d", "arrival_shock_ratio",
    ]
    out = pd.merge_asof(
        out,
        wk_df[wk_merge_cols].sort_values("avail_dt"),
        left_on="obs_dt",
        right_on="avail_dt",
        by=["canonical_market", "commodity"],
        direction="backward",
        tolerance=pd.Timedelta(days=10),
    )
    assert (out.loc[out["avail_dt"].notna(), "avail_dt"] <= out.loc[out["avail_dt"].notna(), "obs_dt"]).all()
    out = out.drop(columns=["avail_dt"])

    out = pd.merge_asof(
        out,
        mo_df[["canonical_market", "commodity", "avail_dt", "arrival_prev_month_tonnes"]].sort_values("avail_dt"),
        left_on="obs_dt",
        right_on="avail_dt",
        by=["canonical_market", "commodity"],
        direction="backward",
        tolerance=pd.Timedelta(days=45),
    )
    assert (out.loc[out["avail_dt"].notna(), "avail_dt"] <= out.loc[out["avail_dt"].notna(), "obs_dt"]).all()
    out = out.drop(columns=["avail_dt", "obs_dt"])
    return out.sort_values("_orig_idx").drop(columns=["_orig_idx"]).reset_index(drop=True)


def build_exp_c_panel(
    data_path: Path = DATA_PATH,
    weather_path: Path = AGRO_WEATHER_PATH,
    arrivals_path: Path = ARRIVALS_PATH,
) -> pd.DataFrame:
    w_join = build_agro_weather_table(weather_path)
    columns_to_load = [
        "id", "district", "canonical_market", "commodity", "variety", "observation_date",
        "modal_price_per_quintal", "min_price_per_quintal", "max_price_per_quintal",
        "days_since_last_obs", "is_post_hiatus", "gap_segment_id", "is_high_gap_hub",
        "ml_train_eligible", "lag_7", "lag_14", "lag_30",
        "rolling_mean_7", "rolling_mean_14", "rolling_mean_30",
    ]
    df = pd.read_parquet(data_path, columns=columns_to_load)
    df = df[df["ml_train_eligible"] == True].copy()
    df = df.sort_values(
        by=["canonical_market", "commodity", "observation_date", "variety", "id"]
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
    df = df.merge(w_join, left_on=["district", "observation_date"], right_on=["district", "join_date"], how="left").drop(
        columns=["join_date"]
    )

    wk_df, mo_df = build_arrival_tables(arrivals_path)
    df = attach_leak_free_arrivals(df, wk_df, mo_df)

    date_series = pd.to_datetime(df["observation_date"])
    df["month"] = date_series.dt.month.astype("int32")
    df["dayofweek"] = date_series.dt.day_of_week.astype("int32")
    df["weekofyear"] = date_series.dt.isocalendar().week.astype("int32")

    for col in ["canonical_market", "commodity", "variety"]:
        df[col] = df[col].astype("category")
    return df


def compute_actionable_signal(
    current_price: float,
    pred_t7: float,
    pred_t30: float,
    arrival_shock_ratio: float | None,
) -> str:
    if (arrival_shock_ratio is not None and not np.isnan(arrival_shock_ratio) and arrival_shock_ratio >= 1.5) or (
        pred_t7 < current_price * 0.97
    ) or (pred_t30 < current_price * 0.95):
        return "CRASH_WARNING"
    if (pred_t7 > current_price * 1.02) or (pred_t30 > current_price * 1.03):
        return "HOLD"
    return "SELL_NOW"


MAX_OBSERVATION_AGE_DAYS = 7
MIN_PAIR_HISTORY_ROWS = 30
LOG_RETURN_CLIP_BOUNDS = {
    "t7": (-0.35, 0.35),
    "t30": (-0.50, 0.50),
}


def select_dominant_latest_rows(
    df: pd.DataFrame,
    min_history_rows: int = MIN_PAIR_HISTORY_ROWS,
    exclude_high_gap_only: bool = False,
) -> pd.DataFrame:
    """
    Pick one representative latest row per (canonical_market, commodity), preferring:
      1. Pairs with sufficient history (>= min_history_rows), excluding Tier-1 high-gap hubs.
      2. Each pair's exact latest observation_date.
      3. The historically most frequent (modal) variety on that latest date rather than alphabetical tail(1).
    """
    if df.empty:
        return df.copy()

    work = df.copy()
    if exclude_high_gap_only and "is_high_gap_hub" in work.columns:
        non_hub = work[work["is_high_gap_hub"] != True]
        if not non_hub.empty:
            work = non_hub
    elif "ml_train_eligible" in work.columns:
        eligible = work[work["ml_train_eligible"] == True]
        if not eligible.empty:
            work = eligible

    pair_counts = work.groupby(["canonical_market", "commodity"], sort=False)["observation_date"].transform("size")
    work = work[pair_counts >= min_history_rows].copy()
    if work.empty:
        return work

    work["_var_hist_count"] = work.groupby(["canonical_market", "commodity", "variety"], sort=False)[
        "observation_date"
    ].transform("size")
    work["_max_pair_date"] = work.groupby(["canonical_market", "commodity"], sort=False)[
        "observation_date"
    ].transform("max")
    on_latest = work[work["observation_date"] == work["_max_pair_date"]].copy()
    sort_cols = ["canonical_market", "commodity", "_var_hist_count"]
    if "id" in on_latest.columns:
        sort_cols.append("id")
    selected = on_latest.sort_values(sort_cols).groupby(["canonical_market", "commodity"], as_index=False, sort=False).tail(1)
    return selected.drop(columns=["_var_hist_count", "_max_pair_date"]).reset_index(drop=True)


def clip_log_returns(pred_log_t7, pred_log_t30):
    """Clamp predicted log-returns to conservative agronomic stability bounds."""
    lo7, hi7 = LOG_RETURN_CLIP_BOUNDS["t7"]
    lo30, hi30 = LOG_RETURN_CLIP_BOUNDS["t30"]
    return np.clip(pred_log_t7, lo7, hi7), np.clip(pred_log_t30, lo30, hi30)


def _load_serving_models() -> tuple[dict, dict, str]:
    """Load promoted Exp D bundle when present, falling back to legacy Exp C artifacts only if absent."""
    if BEST_MODEL_PATH.exists():
        bundle = joblib.load(BEST_MODEL_PATH)
        return bundle["models"]["t7"], bundle["models"]["t30"], "Exp D • LightGBM"
    if not MODEL_T7_PATH.exists() or not MODEL_T30_PATH.exists():
        raise FileNotFoundError("Serialized Kisan OS models not found.")
    return joblib.load(MODEL_T7_PATH), joblib.load(MODEL_T30_PATH), "Exp C • LightGBM"


def load_preloaded_state() -> dict:
    """Load promoted models and reference tables once for warm worker serving."""
    bundle_t7, bundle_t30, model_version = _load_serving_models()
    return {
        "bundle_t7": bundle_t7,
        "bundle_t30": bundle_t30,
        "model_version": model_version,
        "w_join": build_agro_weather_table(AGRO_WEATHER_PATH),
        "arrivals": build_arrival_tables(ARRIVALS_PATH),
    }


def predict_mandi_forecast(
    canonical_market: str,
    commodity: str,
    preloaded: dict | None = None,
) -> dict:
    if preloaded is not None:
        bundle_t7 = preloaded["bundle_t7"]
        bundle_t30 = preloaded["bundle_t30"]
        model_version = preloaded.get("model_version", "Exp D • LightGBM")
        w_join = preloaded["w_join"]
        wk_all, mo_all = preloaded["arrivals"]
    else:
        bundle_t7, bundle_t30, model_version = _load_serving_models()
        w_join = None
        wk_all = None
        mo_all = None

    # Load latest observation row for the requested (canonical_market, commodity)
    columns_to_load = [
        "id", "district", "canonical_market", "commodity", "variety", "observation_date",
        "modal_price_per_quintal", "min_price_per_quintal", "max_price_per_quintal",
        "days_since_last_obs", "is_post_hiatus", "gap_segment_id", "is_high_gap_hub",
        "ml_train_eligible", "lag_7", "lag_14", "lag_30",
        "rolling_mean_7", "rolling_mean_14", "rolling_mean_30",
    ]
    if all(f in UPAG_FEATURE_COLS or True for f in []) and any(f in bundle_t7["features"] for f in UPAG_FEATURE_COLS):
        columns_to_load = columns_to_load + UPAG_FEATURE_COLS
    sub = pd.read_parquet(
        DATA_PATH,
        columns=columns_to_load,
        filters=[
            ("canonical_market", "==", canonical_market),
            ("commodity", "==", commodity),
        ],
    )
    if sub.empty:
        raise ValueError("NO_HISTORY")

    sub = select_dominant_latest_rows(sub, min_history_rows=1, exclude_high_gap_only=True)
    if sub.empty:
        raise ValueError("NO_HISTORY")
    district = str(sub["district"].iloc[0])
    obs_date = str(sub["observation_date"].iloc[0])
    ref_today = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None).normalize()
    age_days = max(0, int((ref_today - pd.to_datetime(obs_date)).days))
    freshness = "FRESH"

    # Tier-2 anchor: if daily quote > 7 days old, check official Agmarknet recent monthly clearing price
    if age_days > MAX_OBSERVATION_AGE_DAYS and MONTHLY_PRICES_PATH.exists():
        mp_df = pd.read_parquet(MONTHLY_PRICES_PATH)
        mp_df = _expand_arrival_commodity_aliases(
            mp_df.assign(observation_date=mp_df["report_month"])
        )
        m_hit = mp_df[
            (mp_df["canonical_market"] == canonical_market) & (mp_df["commodity"] == commodity)
        ].sort_values("report_month")
        if not m_hit.empty:
            mr = m_hit.iloc[-1]
            anchor_dt = (pd.to_datetime(f"{mr['report_month']}-01") + pd.offsets.MonthEnd(0)).strftime("%Y-%m-%d")
            anchor_age = max(0, int((ref_today - pd.to_datetime(anchor_dt)).days))
            if anchor_age <= MAX_OBSERVATION_AGE_DAYS and anchor_dt > obs_date:
                cur_m = float(mr["monthly_modal_price"])
                prev_m = float(mr["prev_month_modal_price"]) if pd.notna(mr.get("prev_month_modal_price")) else np.nan
                sub["observation_date"] = anchor_dt
                sub["days_since_last_obs"] = float(max(1, (pd.to_datetime(anchor_dt) - pd.to_datetime(obs_date)).days))
                sub["is_post_hiatus"] = bool(sub["days_since_last_obs"].iloc[0] >= 8.0)
                sub["modal_price_per_quintal"] = cur_m
                sub["min_price_per_quintal"] = cur_m
                sub["max_price_per_quintal"] = cur_m
                sub["lag_7"] = np.nan
                sub["lag_14"] = np.nan
                sub["lag_30"] = prev_m
                sub["rolling_mean_7"] = cur_m
                sub["rolling_mean_14"] = cur_m
                sub["rolling_mean_30"] = float(np.nanmean([prev_m, cur_m])) if np.isfinite(prev_m) else cur_m
                if "price_to_msp_ratio" in sub.columns and "official_msp" in sub.columns:
                    msp_v = sub["official_msp"].iloc[0]
                    sub["price_to_msp_ratio"] = float(cur_m / msp_v) if pd.notna(msp_v) and float(msp_v) > 0 else np.nan
                obs_date = anchor_dt
                age_days = anchor_age
                freshness = "MONTHLY_ANCHORED"

    if age_days > MAX_OBSERVATION_AGE_DAYS:
        cur_price = float(sub["modal_price_per_quintal"].iloc[0])
        return {
            "available": False,
            "reason": "STALE_DATA",
            "canonical_market": canonical_market,
            "commodity": commodity,
            "district": district,
            "as_of_date": obs_date,
            "age_days": age_days,
            "last_observed_price": round(cur_price, 2),
            "message": f"Latest mandi report is {age_days} days old ({obs_date}); awaiting fresh arrival update.",
        }

    # District crop previous median from same commodity/district
    dist_sub = pd.read_parquet(
        DATA_PATH,
        columns=["observation_date", "modal_price_per_quintal"],
        filters=[("district", "==", district), ("commodity", "==", commodity)],
    )
    prev_dist = dist_sub[dist_sub["observation_date"] < obs_date]
    if not prev_dist.empty:
        latest_prev_dt = prev_dist["observation_date"].max()
        sub["district_crop_prev_median"] = float(
            prev_dist.loc[prev_dist["observation_date"] == latest_prev_dt, "modal_price_per_quintal"].median()
        )
    else:
        sub["district_crop_prev_median"] = np.nan

    sub["price_spread"] = sub["max_price_per_quintal"] - sub["min_price_per_quintal"]
    sub["spread_ratio"] = sub["price_spread"] / sub["modal_price_per_quintal"].clip(lower=1.0)

    if w_join is None:
        w_join = build_agro_weather_table(AGRO_WEATHER_PATH)
    sub = sub.merge(
        w_join[w_join["district"] == district],
        left_on=["district", "observation_date"],
        right_on=["district", "join_date"],
        how="left",
    ).drop(columns=["join_date"])

    if wk_all is None or mo_all is None:
        wk_all, mo_all = build_arrival_tables(ARRIVALS_PATH)
    wk_df = wk_all[(wk_all["canonical_market"] == canonical_market) & (wk_all["commodity"] == commodity)].copy()
    mo_df = mo_all[(mo_all["canonical_market"] == canonical_market) & (mo_all["commodity"] == commodity)].copy()
    sub = attach_leak_free_arrivals(sub, wk_df, mo_df)

    date_series = pd.to_datetime(sub["observation_date"])
    sub["month"] = date_series.dt.month.astype("int32")
    sub["dayofweek"] = date_series.dt.day_of_week.astype("int32")
    sub["weekofyear"] = date_series.dt.isocalendar().week.astype("int32")

    cats = bundle_t7["categories"]
    for col in ["canonical_market", "commodity", "variety"]:
        sub[col] = pd.Categorical(sub[col], categories=cats[col])

    cur_price = float(sub["modal_price_per_quintal"].iloc[0])
    raw_log_t7 = float(bundle_t7["model"].predict(sub[bundle_t7["features"]])[0])
    raw_log_t30 = float(bundle_t30["model"].predict(sub[bundle_t30["features"]])[0])
    clipped_t7, clipped_t30 = clip_log_returns(raw_log_t7, raw_log_t30)
    pred_t7 = float(cur_price * np.exp(clipped_t7))
    pred_t30 = float(cur_price * np.exp(clipped_t30))
    shock_raw = sub["arrival_shock_ratio"].iloc[0]
    shock_val = None if pd.isna(shock_raw) else round(float(shock_raw), 3)
    msp_val = None if ("official_msp" not in sub.columns or pd.isna(sub["official_msp"].iloc[0])) else round(float(sub["official_msp"].iloc[0]), 2)
    msp_ratio = None if ("price_to_msp_ratio" not in sub.columns or pd.isna(sub["price_to_msp_ratio"].iloc[0])) else round(float(sub["price_to_msp_ratio"].iloc[0]), 3)
    norm_arr = (
        None
        if ("normalized_arrival_per_market" not in sub.columns or pd.isna(sub["normalized_arrival_per_market"].iloc[0]))
        else round(float(sub["normalized_arrival_per_market"].iloc[0]), 2)
    )

    return {
        "available": True,
        "freshness": freshness,
        "price_source": "agmarknet_monthly" if freshness == "MONTHLY_ANCHORED" else "daily_spot",
        "age_days": age_days,
        "model_version": model_version,
        "canonical_market": canonical_market,
        "commodity": commodity,
        "district": district,
        "as_of_date": obs_date,
        "current_price": round(cur_price, 2),
        "predicted_price_t7": round(pred_t7, 2),
        "predicted_price_t30": round(pred_t30, 2),
        "pct_change_t7": round(((pred_t7 - cur_price) / cur_price) * 100.0, 2),
        "pct_change_t30": round(((pred_t30 - cur_price) / cur_price) * 100.0, 2),
        "arrival_shock_ratio": shock_val,
        "normalized_arrival_per_market": norm_arr,
        "official_msp": msp_val,
        "price_to_msp_ratio": msp_ratio,
        "signal": compute_actionable_signal(cur_price, pred_t7, pred_t30, shock_val),
    }


def _safe_predict(canonical_market: str, commodity: str, preloaded: dict | None = None) -> dict:
    try:
        return predict_mandi_forecast(canonical_market, commodity, preloaded=preloaded)
    except ValueError:
        return {
            "available": False,
            "reason": "NO_HISTORY",
            "message": "No historical forecast data available for this market and commodity.",
        }
    except Exception:
        return {
            "available": False,
            "reason": "PIPELINE_ERROR",
            "message": "Forecast service is temporarily unavailable.",
        }


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--serve":
        try:
            state = load_preloaded_state()
        except Exception:
            print(json.dumps({"ready": False, "message": "Failed to initialize forecast worker."}), flush=True)
            sys.exit(1)
        print(json.dumps({"ready": True}), flush=True)
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
                mkt = str(req.get("canonical_market", "")).strip()
                crop = str(req.get("commodity", "")).strip()
                if not mkt or not crop:
                    resp = {"available": False, "reason": "INVALID_INPUT", "message": "Both canonical_market and commodity are required."}
                else:
                    resp = _safe_predict(mkt, crop, preloaded=state)
            except Exception:
                resp = {"available": False, "reason": "PIPELINE_ERROR", "message": "Forecast service is temporarily unavailable."}
            print(json.dumps(resp), flush=True)
    elif len(sys.argv) >= 3:
        out = _safe_predict(sys.argv[1], sys.argv[2])
        print(json.dumps(out))
