#!/usr/bin/env python3
"""
scripts/generate_live_forecasts.py
Lightweight Batch Inference Generator for Kisan OS using Promoted Exp D Model.

Loads:
  - artifacts/kisan_os_best_model.joblib (Exp D t+7 & t+30 LightGBM regressors)
  - kisan_os_ml_ready.parquet (latest feature snapshot per UP canonical market & crop)
  - frontend/src/data/step2_4_alias_dictionary.json (213 canonical UP markets)

Outputs:
  - frontend/public/data/live_forecasts.json (compact CDN-ready JSON for Vercel)
  - artifacts/live_forecasts_manifest.json (generation telemetry & sanity metrics)
"""

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

from artifacts.models.feature_pipeline import (
    AGRO_WEATHER_PATH,
    ARRIVALS_PATH,
    DATA_PATH,
    MAX_OBSERVATION_AGE_DAYS,
    MIN_PAIR_HISTORY_ROWS,
    attach_leak_free_arrivals,
    build_agro_weather_table,
    build_arrival_tables,
    clip_log_returns,
    compute_actionable_signal,
    select_dominant_latest_rows,
)
from scripts.run_exp_d_upag import UPAG_FEATURES

BEST_MODEL_PATH = ROOT_DIR / "artifacts" / "kisan_os_best_model.joblib"
ALIAS_DICT_PATH = ROOT_DIR / "frontend" / "src" / "data" / "step2_4_alias_dictionary.json"
OUT_JSON_PATH = ROOT_DIR / "frontend" / "public" / "data" / "live_forecasts.json"
MANIFEST_PATH = ROOT_DIR / "artifacts" / "live_forecasts_manifest.json"

TARGET_COMMODITIES = [
    "Potato",
    "Wheat",
    "Onion",
    "Tomato",
    "Rice",
    "Green Chilli",
    "Mustard",
    "Maize",
    "Garlic",
    "Cauliflower",
    "Brinjal",
    "Apple",
    "Banana",
    "Bengal Gram(Gram)(Whole)",
    "Paddy(Common)",
    "Paddy(Dhan)(Common)",
    "Arhar (Tur/Red Gram)(Whole)",
    "Lentil(Masur)(Whole)",
]


def main():
    t0 = time.time()
    if not BEST_MODEL_PATH.exists():
        raise FileNotFoundError(f"Promoted model bundle missing: {BEST_MODEL_PATH}")

    if not DATA_PATH.exists():
        if OUT_JSON_PATH.exists():
            print(
                f"[LiveForecasts] {DATA_PATH.name} missing on runner; preserving existing {OUT_JSON_PATH}."
            )
            return
        raise FileNotFoundError(f"{DATA_PATH} missing and no pre-built {OUT_JSON_PATH} exists.")

    bundle = joblib.load(BEST_MODEL_PATH)
    m_t7 = bundle["models"]["t7"]
    m_t30 = bundle["models"]["t30"]

    alias_data = json.loads(ALIAS_DICT_PATH.read_text(encoding="utf-8"))
    canon_mkts = sorted({p["canonical_market"] for p in alias_data["approved_pairs"]})

    cols = [
        "id", "district", "canonical_market", "commodity", "variety", "observation_date",
        "modal_price_per_quintal", "min_price_per_quintal", "max_price_per_quintal",
        "days_since_last_obs", "is_post_hiatus", "gap_segment_id", "is_high_gap_hub",
        "ml_train_eligible", "lag_7", "lag_14", "lag_30",
        "rolling_mean_7", "rolling_mean_14", "rolling_mean_30",
    ] + UPAG_FEATURES

    print(f"[LiveForecasts] Reading latest UP snapshots from {DATA_PATH.name}...")
    df = pd.read_parquet(
        DATA_PATH,
        columns=cols,
        filters=[
            ("commodity", "in", TARGET_COMMODITIES),
            ("canonical_market", "in", canon_mkts),
        ],
    )
    if df.empty:
        raise RuntimeError("No matching canonical UP rows found in kisan_os_ml_ready.parquet.")

    df = df.sort_values(
        by=["canonical_market", "commodity", "observation_date", "variety", "id"]
    ).reset_index(drop=True)

    # Compute exact district_crop_prev_median matching training pipeline
    dist_daily = (
        df.groupby(["district", "commodity", "observation_date"], as_index=False)["modal_price_per_quintal"]
        .median()
        .rename(columns={"modal_price_per_quintal": "_dist_day_median"})
        .sort_values(["district", "commodity", "observation_date"])
        .reset_index(drop=True)
    )
    dist_daily["district_crop_prev_median"] = (
        dist_daily.groupby(["district", "commodity"], sort=False)["_dist_day_median"]
        .shift(1)
        .astype("float32")
    )

    # Keep exact latest dominant-variety observation row per (canonical_market, commodity)
    latest = select_dominant_latest_rows(df, min_history_rows=MIN_PAIR_HISTORY_ROWS)
    del df
    if latest.empty:
        raise RuntimeError("No eligible (canonical_market, commodity) pairs met minimum history requirement.")

    latest = latest.merge(
        dist_daily[["district", "commodity", "observation_date", "district_crop_prev_median"]],
        on=["district", "commodity", "observation_date"],
        how="left",
    )
    del dist_daily

    latest["price_spread"] = (latest["max_price_per_quintal"] - latest["min_price_per_quintal"]).astype("float32")
    latest["spread_ratio"] = (latest["price_spread"] / latest["modal_price_per_quintal"].clip(lower=1.0)).astype("float32")

    w_join = build_agro_weather_table(AGRO_WEATHER_PATH)
    latest = latest.merge(
        w_join,
        left_on=["district", "observation_date"],
        right_on=["district", "join_date"],
        how="left",
    ).drop(columns=["join_date"])
    del w_join

    wk_df, mo_df = build_arrival_tables(ARRIVALS_PATH)
    wk_df = wk_df[wk_df["commodity"].isin(TARGET_COMMODITIES)].copy()
    mo_df = mo_df[mo_df["commodity"].isin(TARGET_COMMODITIES)].copy()
    latest = attach_leak_free_arrivals(latest, wk_df, mo_df)
    del wk_df, mo_df

    date_series = pd.to_datetime(latest["observation_date"])
    latest["month"] = date_series.dt.month.astype("int32")
    latest["dayofweek"] = date_series.dt.day_of_week.astype("int32")
    latest["weekofyear"] = date_series.dt.isocalendar().week.astype("int32")

    mkt_strs = latest["canonical_market"].astype(str).tolist()
    crop_strs = latest["commodity"].astype(str).tolist()

    cats = m_t7["categories"]
    for col in ["canonical_market", "commodity", "variety"]:
        latest[col] = pd.Categorical(latest[col], categories=cats[col])

    # Run vectorized Exp D t+7 & t+30 predictions (identical log-return transform + conservative bounds)
    cur_prices = latest["modal_price_per_quintal"].astype(float).to_numpy()
    raw_log_t7 = m_t7["model"].predict(latest[m_t7["features"]])
    raw_log_t30 = m_t30["model"].predict(latest[m_t30["features"]])
    pred_log_t7, pred_log_t30 = clip_log_returns(raw_log_t7, raw_log_t30)
    pred_t7_arr = cur_prices * np.exp(pred_log_t7)
    pred_t30_arr = cur_prices * np.exp(pred_log_t30)

    ref_date_str = str(latest["observation_date"].max())
    age_days_arr = (
        (pd.to_datetime(ref_date_str) - pd.to_datetime(latest["observation_date"])).dt.days
        .clip(lower=0)
        .astype(int)
        .to_numpy()
    )

    forecasts = {}
    signal_counts = {"SELL_NOW": 0, "HOLD": 0, "CRASH_WARNING": 0}
    active_count = 0
    stale_count = 0
    max_as_of = ref_date_str

    for idx, row in enumerate(latest.itertuples(index=False)):
        cur = float(cur_prices[idx])
        if not np.isfinite(cur) or cur <= 0:
            continue

        as_of = str(row.observation_date)
        age_d = int(age_days_arr[idx])
        mkt = mkt_strs[idx]
        crop = crop_strs[idx]

        if age_d > MAX_OBSERVATION_AGE_DAYS:
            stale_count += 1
            forecasts[f"{mkt}::{crop}"] = {
                "available": False,
                "reason": "STALE_DATA",
                "canonical_market": mkt,
                "commodity": crop,
                "district": str(row.district),
                "as_of_date": as_of,
                "age_days": age_d,
                "last_observed_price": round(cur, 2),
            }
            continue

        active_count += 1
        p7 = float(pred_t7_arr[idx])
        p30 = float(pred_t30_arr[idx])
        shock_raw = row.arrival_shock_ratio
        shock_val = None if pd.isna(shock_raw) else round(float(shock_raw), 3)
        sig = compute_actionable_signal(cur, p7, p30, shock_val)
        signal_counts[sig] = signal_counts.get(sig, 0) + 1

        msp_val = None if pd.isna(row.official_msp) else round(float(row.official_msp), 2)
        msp_ratio = None if pd.isna(row.price_to_msp_ratio) else round(float(row.price_to_msp_ratio), 3)
        norm_arr = (
            None
            if pd.isna(row.normalized_arrival_per_market)
            else round(float(row.normalized_arrival_per_market), 2)
        )

        forecasts[f"{mkt}::{crop}"] = {
            "available": True,
            "freshness": "FRESH",
            "age_days": age_d,
            "canonical_market": mkt,
            "commodity": crop,
            "district": str(row.district),
            "as_of_date": as_of,
            "current_price": round(cur, 2),
            "predicted_price_t7": round(p7, 2),
            "predicted_price_t30": round(p30, 2),
            "pct_change_t7": round(((p7 - cur) / cur) * 100.0, 2),
            "pct_change_t30": round(((p30 - cur) / cur) * 100.0, 2),
            "arrival_shock_ratio": shock_val,
            "normalized_arrival_per_market": norm_arr,
            "official_msp": msp_val,
            "price_to_msp_ratio": msp_ratio,
            "signal": sig,
        }

    out_payload = {
        "metadata": {
            "model": "Exp D • LightGBM",
            "experiment": bundle.get("experiment", "Exp D (UPAG + Multi-Frequency Arrivals)"),
            "promoted_at_utc": bundle.get("promoted_at_utc"),
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "latest_as_of_date": max_as_of,
            "max_observation_age_days": MAX_OBSERVATION_AGE_DAYS,
            "total_forecasts": active_count,
            "stale_pairs_flagged": stale_count,
            "total_entries": len(forecasts),
            "markets_covered": int(latest.loc[age_days_arr <= MAX_OBSERVATION_AGE_DAYS, "canonical_market"].nunique()),
            "commodities_covered": sorted({v["commodity"] for v in forecasts.values() if v.get("available", True)}),
        },
        "forecasts": forecasts,
    }

    OUT_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Compact JSON serialization keeps bundle lightweight for fast CDN delivery
    OUT_JSON_PATH.write_text(json.dumps(out_payload, separators=(",", ":")), encoding="utf-8")
    size_kb = round(OUT_JSON_PATH.stat().st_size / 1024.0, 1)

    manifest = {
        "generated_at_utc": out_payload["metadata"]["generated_at_utc"],
        "model": out_payload["metadata"]["model"],
        "total_forecasts": active_count,
        "stale_pairs_flagged": stale_count,
        "total_entries": len(forecasts),
        "markets_covered": out_payload["metadata"]["markets_covered"],
        "latest_as_of_date": max_as_of,
        "max_observation_age_days": MAX_OBSERVATION_AGE_DAYS,
        "output_path": str(OUT_JSON_PATH.relative_to(ROOT_DIR)),
        "file_size_kb": size_kb,
        "signal_distribution": signal_counts,
        "elapsed_seconds": round(time.time() - t0, 2),
    }
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(
        f"[LiveForecasts] Wrote {active_count:,} fresh + {stale_count:,} stale Exp D entries to "
        f"{OUT_JSON_PATH} ({size_kb} KB) in {manifest['elapsed_seconds']}s."
    )
    print(f"[LiveForecasts] Signals: {signal_counts}")


if __name__ == "__main__":
    main()
