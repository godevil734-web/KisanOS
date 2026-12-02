#!/usr/bin/env python3
"""
scripts/daily_sync.py
Automated Daily Delta Sync Pipeline for Kisan OS (UP Mandis Only).

1. Daily Delta:
   - Fetches latest UP mandi prices from data.gov.in (filters[state]=Uttar Pradesh, limit=500,
     parsed DD/MM/YYYY and sorted descending by arrival_date).
   - Fetches latest 7-day Open-Meteo agro-weather across 74 UP districts and upserts into
     artifacts/up_districts_agro_weather_2021_2026.parquet.
2. Weekly & Monthly Arrivals:
   - Fetches current & previous week/month UP wholesale arrivals (state=34, source_priority=1)
     from Agmarknet 2.0, deduplicates on (observation_date, canonical_market, commodity),
     and upserts into artifacts/up_mandi_arrivals_primary.parquet (strict NaN preservation).
3. Frontend Cache Busting:
   - Writes artifacts/live_mandi_cache_manifest.json with latest_arrival_date and cache_bust_ts.

Strict Constraints:
  - Leaves step2_3_proposed_213_aliases.csv, human_verification_workbook.csv, and
    artifacts/up_mandi_arrivals_ceda.parquet completely untouched.
"""

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

from scripts.fetch_agmarknet_primary import (
    fetch_json_with_retry,
    fetch_weekly_month,
    parse_arrivals_table,
    sanitize_crop_name,
)

ARTIFACTS_DIR = ROOT_DIR / "artifacts"
CACHE_DIR = ROOT_DIR / ".cache"
ENV_PATH = ROOT_DIR / "backend" / ".env"
QUEUE_PATH = ARTIFACTS_DIR / "queued_up_commodities.json"
PRIMARY_ARRIVALS_PARQUET = ARTIFACTS_DIR / "up_mandi_arrivals_primary.parquet"
AGRO_WEATHER_PARQUET = ARTIFACTS_DIR / "up_districts_agro_weather_2021_2026.parquet"
DAILY_PRICES_PARQUET = ARTIFACTS_DIR / "up_daily_prices_latest.parquet"
CACHE_MANIFEST_PATH = ARTIFACTS_DIR / "live_mandi_cache_manifest.json"


def load_env_key(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s.startswith(f"{name}="):
                return s.split("=", 1)[1].strip().strip("\"'")
    return ""


def sync_daily_prices(dry_run: bool = False) -> dict:
    api_key = load_env_key("DATA_GOV_API_KEY") or load_env_key("DATA_GOV_IN_API_KEY")
    rid = load_env_key("DATA_GOV_RESOURCE_ID") or "9ef84268-d588-465a-a308-a864a43d0070"
    if not api_key:
        print("[DailySync] DATA_GOV_API_KEY missing; skipping data.gov.in sync.")
        return {"rows": 0, "latest_arrival_date": None}

    params = urllib.parse.urlencode({
        "api-key": api_key,
        "format": "json",
        "limit": "500",
        "filters[state]": "Uttar Pradesh",
    })
    url = f"https://api.data.gov.in/resource/{rid}?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": "KisanOS-DailySync/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"[DailySync] data.gov.in fetch warning (non-fatal): {exc}")
        return {"rows": 0, "latest_arrival_date": None, "warning": str(exc)}

    records = payload.get("records", [])
    if not records:
        print("[DailySync] data.gov.in returned 0 UP records.")
        return {"rows": 0, "latest_arrival_date": None}

    df = pd.DataFrame(records)
    df["_parsed_dt"] = pd.to_datetime(df["arrival_date"], dayfirst=True, errors="coerce")
    df = df.sort_values("_parsed_dt", ascending=False).drop(columns=["_parsed_dt"]).reset_index(drop=True)
    latest_date = str(df["arrival_date"].iloc[0])

    if not dry_run:
        ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
        df.to_parquet(DAILY_PRICES_PARQUET, index=False)
        manifest = {
            "latest_arrival_date": latest_date,
            "total_records": int(len(df)),
            "synced_at_utc": datetime.now(timezone.utc).isoformat(),
            "cache_bust_ts": int(datetime.now(timezone.utc).timestamp()),
            "source": "data.gov.in",
        }
        CACHE_MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print(f"[DailySync] data.gov.in UP prices: {len(df)} rows | latest arrival_date={latest_date} (dry_run={dry_run})")
    return {"rows": int(len(df)), "latest_arrival_date": latest_date}


def sync_7d_open_meteo_weather(dry_run: bool = False) -> dict:
    if not AGRO_WEATHER_PARQUET.exists():
        print(f"[DailySync] Missing {AGRO_WEATHER_PARQUET}; skipping weather delta.")
        return {"rows": 0, "max_date": None}

    w_existing = pd.read_parquet(AGRO_WEATHER_PARQUET)
    dist_coords = w_existing[["district", "latitude", "longitude"]].drop_duplicates(subset=["district"]).reset_index(drop=True)

    new_rows = []
    batch_size = 25
    for b_start in range(0, len(dist_coords), batch_size):
        batch = dist_coords.iloc[b_start : b_start + batch_size]
        lats = ",".join(f"{r.latitude:.4f}" for r in batch.itertuples())
        lons = ",".join(f"{r.longitude:.4f}" for r in batch.itertuples())
        url = (
            f"https://api.open-meteo.com/v1/forecast?"
            f"latitude={lats}&longitude={lons}"
            f"&past_days=7&forecast_days=1"
            f"&daily=temperature_2m_max,temperature_2m_min,precipitation_sum,"
            f"et0_fao_evapotranspiration,soil_moisture_0_to_7cm_mean,"
            f"soil_moisture_7_to_28cm_mean,shortwave_radiation_sum,vapour_pressure_deficit_max"
            f"&timezone=Asia/Kolkata"
        )
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            print(f"[DailySync] Open-Meteo batch warning (non-fatal): {exc}")
            continue
        items = payload if isinstance(payload, list) else [payload]
        for row_meta, wdata in zip(batch.itertuples(), items):
            daily = wdata.get("daily", {})
            times = daily.get("time", [])
            tmax = daily.get("temperature_2m_max", [])
            tmin = daily.get("temperature_2m_min", [])
            prcp = daily.get("precipitation_sum", [])
            et0 = daily.get("et0_fao_evapotranspiration", [])
            sm0 = daily.get("soil_moisture_0_to_7cm_mean", [])
            sm7 = daily.get("soil_moisture_7_to_28cm_mean", [])
            rad = daily.get("shortwave_radiation_sum", [])
            vpd = daily.get("vapour_pressure_deficit_max", [])
            for i, dt in enumerate(times):
                new_rows.append({
                    "district": row_meta.district,
                    "weather_date": dt,
                    "latitude": row_meta.latitude,
                    "longitude": row_meta.longitude,
                    "temp_max": tmax[i] if i < len(tmax) else np.nan,
                    "temp_min": tmin[i] if i < len(tmin) else np.nan,
                    "precipitation_sum": prcp[i] if i < len(prcp) else np.nan,
                    "et0": et0[i] if i < len(et0) else np.nan,
                    "soil_moisture": sm0[i] if i < len(sm0) else np.nan,
                    "soil_moisture_7_to_28cm": sm7[i] if i < len(sm7) else np.nan,
                    "shortwave_radiation_sum": rad[i] if i < len(rad) else np.nan,
                    "vpd_max": vpd[i] if i < len(vpd) else np.nan,
                })

    delta_df = pd.DataFrame(new_rows)
    max_dt = str(delta_df["weather_date"].max()) if not delta_df.empty else None
    if not dry_run and not delta_df.empty:
        merged = pd.concat([w_existing, delta_df], ignore_index=True)
        merged = merged.drop_duplicates(subset=["district", "weather_date"], keep="last")
        merged = merged.sort_values(["district", "weather_date"]).reset_index(drop=True)
        merged.to_parquet(AGRO_WEATHER_PARQUET, index=False)

    print(f"[DailySync] Open-Meteo 7d delta: {len(delta_df)} rows across {dist_coords['district'].nunique()} districts | max_date={max_dt} (dry_run={dry_run})")
    return {"rows": int(len(delta_df)), "max_date": max_dt}


PRIMARY_ARRIVALS_COLS = [
    "observation_date", "state", "district", "canonical_market",
    "commodity", "variety", "arrival_quantity_tonnes",
    "raw_arrival_value", "raw_arrival_unit", "source_name", "published_at",
]


def sync_agmarknet_arrivals(
    dry_run: bool = False,
    max_crops: int | None = None,
    time_budget_sec: int = 900,
) -> dict:
    if not QUEUE_PATH.exists():
        print("[DailySync] Queue metadata missing; skipping Agmarknet delta.")
        return {"fetched_rows": 0, "total_rows": 0}

    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    up_crops = [c for c in queue if c["ml_rows"] > 0]
    if max_crops is not None:
        up_crops = up_crops[:max_crops]

    now = datetime.now()
    prev_month_dt = now.replace(day=1) - timedelta(days=1)
    target_ym = [(prev_month_dt.year, prev_month_dt.month), (now.year, now.month)]
    today_tag = now.strftime("%Y-%m-%d")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    ckpt_path = CACHE_DIR / f"agmarknet_delta_{today_tag}.json"
    ckpt_data: dict[str, list] = {}
    if ckpt_path.exists():
        try:
            ckpt_data = json.loads(ckpt_path.read_text(encoding="utf-8"))
        except Exception:
            ckpt_data = {}

    delta_recs = []
    start_mono = time.monotonic()
    consecutive_empty = 0
    for item in up_crops:
        if time_budget_sec > 0 and (time.monotonic() - start_mono) >= time_budget_sec:
            print(f"[DailySync] Reached Agmarknet time budget ({time_budget_sec}s); checkpointed remaining crops.")
            break
        if consecutive_empty >= 12:
            print("[DailySync] Consecutive empty/blocked Agmarknet responses circuit-breaker triggered; stopping delta cleanly.")
            break

        cname = item["commodity_name"]
        sc = sanitize_crop_name(cname)
        cid = item["agmarknet_id"]

        crop_had_data = False
        for yr, mo in target_ym:
            ckpt_key = f"{cid}:{yr}-{mo:02d}"
            if ckpt_key in ckpt_data:
                cached_recs = ckpt_data[ckpt_key]
                delta_recs.extend(cached_recs)
                if cached_recs:
                    crop_had_data = True
                continue

            recs_for_key = []
            try:
                # Monthly (state=34, >=1.65s throttle enforced inside fetch_json_with_retry)
                m_url = (
                    f"https://api.agmarknet.gov.in/v1/price-trend/wholesale-arrivals-monthly"
                    f"?report_mode=MarketwiseAll&commodity={cid}&year={yr}&month={mo}&state=34&district=0&export=false"
                )
                m_data = fetch_json_with_retry(m_url)
                if isinstance(m_data, dict) and "rows" in m_data:
                    recs_for_key.extend(parse_arrivals_table(m_data, cname, f"{yr}-{mo:02d}-01"))

                # Weekly (paired wk2 + wk4 -> covers weeks 1..4)
                w_recs, _ = fetch_weekly_month(cname, sc, cid, yr, mo)
                recs_for_key.extend(w_recs)
            except Exception as exc:
                print(f"[DailySync] Agmarknet slice warning ({cname} {yr}-{mo:02d}): {exc}")

            if recs_for_key:
                crop_had_data = True
            delta_recs.extend(recs_for_key)
            if not dry_run:
                ckpt_data[ckpt_key] = recs_for_key
                ckpt_path.write_text(json.dumps(ckpt_data), encoding="utf-8")

        consecutive_empty = 0 if crop_had_data else (consecutive_empty + 1)

    total_rows = 0
    if delta_recs and not dry_run:
        ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
        pri_df = (
            pd.read_parquet(PRIMARY_ARRIVALS_PARQUET)
            if PRIMARY_ARRIVALS_PARQUET.exists()
            else pd.DataFrame(columns=PRIMARY_ARRIVALS_COLS)
        )
        d_df = pd.DataFrame(delta_recs)
        d_df["state"] = "Uttar Pradesh"
        # Align columns to canonical 11-column schema
        cols = pri_df.columns.tolist()
        for c in cols:
            if c not in d_df.columns:
                d_df[c] = np.nan
        d_df = d_df[cols]
        combined = pd.concat([pri_df, d_df], ignore_index=True)
        combined = combined.drop_duplicates(
            subset=["observation_date", "canonical_market", "commodity"], keep="last"
        )
        combined = combined.sort_values(["observation_date", "canonical_market", "commodity"]).reset_index(drop=True)
        combined.to_parquet(PRIMARY_ARRIVALS_PARQUET, index=False)
        total_rows = int(len(combined))
    elif PRIMARY_ARRIVALS_PARQUET.exists():
        total_rows = int(len(pd.read_parquet(PRIMARY_ARRIVALS_PARQUET, columns=["observation_date"])))

    print(f"[DailySync] Agmarknet UP arrivals delta: {len(delta_recs)} fetched rows | primary_total={total_rows:,} (dry_run={dry_run})")
    return {"fetched_rows": int(len(delta_recs)), "total_rows": total_rows}


def main():
    parser = argparse.ArgumentParser(description="Kisan OS Automated Daily Delta Sync")
    parser.add_argument("--dry-run", action="store_true", help="Probe live APIs without modifying parquet files")
    parser.add_argument("--max-arrival-crops", type=int, default=None, help="Limit Agmarknet delta crops (for fast testing)")
    parser.add_argument("--time-budget-sec", type=int, default=900, help="Wall-clock budget for Agmarknet delta loop")
    args = parser.parse_args()

    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    print(f"=== KISAN OS DAILY SYNC START (dry_run={args.dry_run}) ===")
    price_res = sync_daily_prices(dry_run=args.dry_run)
    weather_res = sync_7d_open_meteo_weather(dry_run=args.dry_run)
    arr_limit = args.max_arrival_crops if args.max_arrival_crops is not None else (6 if args.dry_run else None)
    arr_res = sync_agmarknet_arrivals(dry_run=args.dry_run, max_crops=arr_limit, time_budget_sec=args.time_budget_sec)

    summary = {
        "dry_run": args.dry_run,
        "daily_prices": price_res,
        "agro_weather": weather_res,
        "agmarknet_arrivals": arr_res,
    }
    print("=== DAILY SYNC SUMMARY ===")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
