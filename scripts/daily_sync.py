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
import hashlib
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

from scripts.backfill_agmarknet_daily import run_backfill as sync_market_details_window
from scripts.fetch_agmarknet_primary import (
    fetch_json_with_retry,
    fetch_weekly_month,
    map_market_to_canonical,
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
DAILY_HISTORY_PARQUET = ARTIFACTS_DIR / "up_daily_prices_history.parquet"
MONTHLY_PRICES_PARQUET = ARTIFACTS_DIR / "up_monthly_prices_2026.parquet"
UNMATCHED_DAILY_JSON = ARTIFACTS_DIR / "daily_unmatched_markets.json"
CACHE_MANIFEST_PATH = ARTIFACTS_DIR / "live_mandi_cache_manifest.json"

PRIORITY_ARRIVAL_CROPS = [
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
    "Paddy(Dhan)(Common)",
    "Arhar (Tur/Red Gram)(Whole)",
    "Lentil (Masur)(Whole)",
]
PRIORITY_ARRIVAL_RANK = {c: idx for idx, c in enumerate(PRIORITY_ARRIVAL_CROPS)}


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


def _deterministic_obs_id(
    state: str, district: str, market_key: str, commodity: str, variety: str, obs_date: str
) -> str:
    v_norm = variety.strip().lower() if variety and variety.strip() else "__null__"
    raw = f"{state.strip().lower()}::{district.strip().lower()}::{market_key.strip().lower()}::{commodity.strip().lower()}::{v_norm}::{obs_date}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _normalize_daily_records(raw_df: pd.DataFrame, ingested_at: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Filter strictly to Uttar Pradesh, validate prices/dates, map canonical markets, and isolate unmatched."""
    if raw_df.empty:
        return pd.DataFrame(), pd.DataFrame()

    df = raw_df.copy()
    df["state"] = df["state"].astype(str).str.strip()
    df = df[df["state"].str.lower() == "uttar pradesh"].copy()
    if df.empty:
        return pd.DataFrame(), pd.DataFrame()

    df["raw_arrival_date"] = df["arrival_date"].astype(str).str.strip()
    parsed_dt = pd.to_datetime(df["raw_arrival_date"], dayfirst=True, errors="coerce")
    df["observation_date"] = parsed_dt.dt.strftime("%Y-%m-%d")
    df = df[df["observation_date"].notna()].copy()

    for col in ("modal_price", "min_price", "max_price"):
        df[col] = pd.to_numeric(df.get(col), errors="coerce")
    df = df[df["modal_price"].notna() & (df["modal_price"] > 0)].copy()
    if df.empty:
        return pd.DataFrame(), pd.DataFrame()

    df["raw_market"] = df["market"].astype(str).str.strip()
    df["district"] = df["district"].astype(str).str.strip()
    df["commodity"] = df["commodity"].astype(str).str.strip()
    df["variety"] = df.get("variety", "Standard").fillna("Standard").astype(str).str.strip()
    df.loc[df["variety"] == "", "variety"] = "Standard"
    df["grade"] = df.get("grade", "FAQ").fillna("FAQ").astype(str).str.strip()
    df.loc[df["grade"] == "", "grade"] = "FAQ"

    df["canonical_market"] = df["raw_market"].map(map_market_to_canonical)
    df["source"] = "data.gov.in:9ef84268"
    df["ingested_at_utc"] = ingested_at

    unmatched = df[df["canonical_market"].isna()][
        ["raw_market", "district", "commodity", "observation_date", "modal_price"]
    ].copy()
    matched = df[df["canonical_market"].notna()].copy()
    if not matched.empty:
        matched["min_price"] = np.where(
            matched["min_price"].notna() & (matched["min_price"] > 0), matched["min_price"], matched["modal_price"]
        )
        matched["max_price"] = np.where(
            matched["max_price"].notna() & (matched["max_price"] > 0), matched["max_price"], matched["modal_price"]
        )
        matched["id"] = [
            _deterministic_obs_id(r.state, r.district, r.canonical_market, r.commodity, r.variety, r.observation_date)
            for r in matched.itertuples(index=False)
        ]
        matched = matched.rename(
            columns={
                "modal_price": "modal_price_per_quintal",
                "min_price": "min_price_per_quintal",
                "max_price": "max_price_per_quintal",
            }
        )
    return matched, unmatched


def sync_daily_prices(dry_run: bool = False) -> dict:
    api_key = load_env_key("DATA_GOV_API_KEY") or load_env_key("DATA_GOV_IN_API_KEY")
    rid = load_env_key("DATA_GOV_RESOURCE_ID") or "9ef84268-d588-465a-a308-a864a43d0070"
    if not api_key:
        print("[DailySync] DATA_GOV_API_KEY missing; skipping data.gov.in sync.")
        return {"rows": 0, "latest_arrival_date": None}

    all_records = []
    offset = 0
    total_upstream = None
    while True:
        params = urllib.parse.urlencode({
            "api-key": api_key,
            "format": "json",
            "limit": "500",
            "offset": str(offset),
            "filters[state.keyword]": "Uttar Pradesh",
        })
        url = f"https://api.data.gov.in/resource/{rid}?{params}"
        req = urllib.request.Request(url, headers={"User-Agent": "KisanOS-DailySync/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            print(f"[DailySync] data.gov.in fetch warning (non-fatal): {exc}")
            if not all_records:
                return {"rows": 0, "latest_arrival_date": None, "warning": str(exc)}
            break

        if total_upstream is None:
            total_upstream = int(payload.get("total", 0) or 0)
        recs = payload.get("records", [])
        all_records.extend(recs)
        if not recs or (total_upstream and len(all_records) >= total_upstream) or len(recs) < 500:
            break
        offset += len(recs)

    if not all_records:
        print("[DailySync] data.gov.in returned 0 UP records.")
        return {"rows": 0, "latest_arrival_date": None}

    ingested_at = datetime.now(timezone.utc).isoformat()
    raw_df = pd.DataFrame(all_records)
    raw_df = raw_df[raw_df["state"].astype(str).str.strip().str.lower() == "uttar pradesh"].copy()
    raw_df["_parsed_dt"] = pd.to_datetime(raw_df["arrival_date"], dayfirst=True, errors="coerce")
    raw_df = raw_df.sort_values("_parsed_dt", ascending=False).drop(columns=["_parsed_dt"]).reset_index(drop=True)
    latest_date = str(raw_df["arrival_date"].iloc[0]) if not raw_df.empty else None

    matched_live, unmatched_live = _normalize_daily_records(raw_df, ingested_at)

    history_total = 0
    if not dry_run:
        ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
        # Accumulate historical daily UP increments without losing prior days
        parts = []
        if DAILY_HISTORY_PARQUET.exists():
            parts.append(pd.read_parquet(DAILY_HISTORY_PARQUET))
        elif DAILY_PRICES_PARQUET.exists():
            # Salvage any pre-upgrade UP records currently in up_daily_prices_latest.parquet before overwriting it
            try:
                prior_raw = pd.read_parquet(DAILY_PRICES_PARQUET)
                if "state" in prior_raw.columns:
                    prior_up = prior_raw[
                        prior_raw["state"].astype(str).str.strip().str.lower() == "uttar pradesh"
                    ].copy()
                    if not prior_up.empty:
                        prior_matched, _ = _normalize_daily_records(prior_up, ingested_at)
                        if not prior_matched.empty:
                            parts.append(prior_matched)
            except Exception as exc:
                print(f"[DailySync] Warning salvaging prior {DAILY_PRICES_PARQUET.name}: {exc}")

        # Keep up_daily_prices_latest.parquet strictly UP-only
        tmp_latest = DAILY_PRICES_PARQUET.with_suffix(".parquet.tmp")
        raw_df.to_parquet(tmp_latest, index=False)
        os.replace(tmp_latest, DAILY_PRICES_PARQUET)

        if not matched_live.empty:
            parts.append(matched_live)

        if parts:
            hist_cols = [
                "id", "state", "district", "canonical_market", "raw_market", "commodity",
                "variety", "grade", "observation_date", "raw_arrival_date",
                "modal_price_per_quintal", "min_price_per_quintal", "max_price_per_quintal",
                "source", "ingested_at_utc",
            ]
            hist = pd.concat(parts, ignore_index=True)
            for hc in hist_cols:
                if hc not in hist.columns:
                    hist[hc] = ""
            hist = hist[hist_cols]
            hist = hist.sort_values(["observation_date", "ingested_at_utc"]).drop_duplicates(
                subset=["canonical_market", "commodity", "variety", "grade", "observation_date"],
                keep="last",
            ).reset_index(drop=True)
            tmp_hist = DAILY_HISTORY_PARQUET.with_suffix(".parquet.tmp")
            hist.to_parquet(tmp_hist, index=False)
            os.replace(tmp_hist, DAILY_HISTORY_PARQUET)
            history_total = int(len(hist))

        # Quarantine unmatched UP markets (never silently drop)
        unmatched_summary = {
            "updated_at_utc": ingested_at,
            "total_unmatched_rows": int(len(unmatched_live)),
            "distinct_unmatched_markets": sorted(unmatched_live["raw_market"].unique().tolist()) if not unmatched_live.empty else [],
            "sample_records": unmatched_live.head(25).to_dict(orient="records") if not unmatched_live.empty else [],
        }
        UNMATCHED_DAILY_JSON.write_text(json.dumps(unmatched_summary, indent=2), encoding="utf-8")

        manifest = {
            "latest_arrival_date": latest_date,
            "total_records": int(len(raw_df)),
            "mapped_records": int(len(matched_live)),
            "unmatched_records": int(len(unmatched_live)),
            "history_total_records": history_total,
            "synced_at_utc": ingested_at,
            "cache_bust_ts": int(datetime.now(timezone.utc).timestamp()),
            "source": "data.gov.in:9ef84268",
        }
        CACHE_MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print(
        f"[DailySync] data.gov.in UP prices: {len(raw_df)} UP rows (mapped={len(matched_live)}, unmatched={len(unmatched_live)}) "
        f"| latest arrival_date={latest_date} | history_total={history_total} (dry_run={dry_run})"
    )
    return {
        "rows": int(len(raw_df)),
        "mapped_rows": int(len(matched_live)),
        "unmatched_rows": int(len(unmatched_live)),
        "history_total": history_total,
        "latest_arrival_date": latest_date,
    }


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
    lookback_months: int = 2,
    priority_only: bool = False,
) -> dict:
    if not QUEUE_PATH.exists():
        print("[DailySync] Queue metadata missing; skipping Agmarknet delta.")
        return {"fetched_rows": 0, "total_rows": 0}

    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    up_crops = [c for c in queue if c["ml_rows"] > 0]
    # Always prioritize core forecast crops before minor/off-season crops so budget/circuit-breaker never starves them
    up_crops.sort(key=lambda c: (PRIORITY_ARRIVAL_RANK.get(c["commodity_name"], 999), -int(c.get("ml_rows", 0))))
    if priority_only:
        up_crops = [c for c in up_crops if c["commodity_name"] in PRIORITY_ARRIVAL_RANK]
    if max_crops is not None:
        up_crops = up_crops[:max_crops]

    now = datetime.now()
    ym_set = []
    cur_dt = now.replace(day=1)
    for _ in range(max(1, lookback_months)):
        ym_set.append((cur_dt.year, cur_dt.month))
        cur_dt = (cur_dt - timedelta(days=1)).replace(day=1)
    target_ym = list(reversed(ym_set))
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
        cname = item["commodity_name"]
        is_priority = cname in PRIORITY_ARRIVAL_RANK
        if time_budget_sec > 0 and (time.monotonic() - start_mono) >= time_budget_sec:
            print(f"[DailySync] Reached Agmarknet time budget ({time_budget_sec}s); checkpointed remaining crops.")
            break
        if not is_priority and consecutive_empty >= 20:
            print("[DailySync] Consecutive empty non-priority Agmarknet responses circuit-breaker triggered; stopping delta cleanly.")
            break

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

        if is_priority:
            consecutive_empty = 0
        else:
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


def sync_agmarknet_monthly_prices(dry_run: bool = False) -> dict:
    """
    Fetch official UP monthly market-wise modal prices (no-captcha Agmarknet price-trend endpoint)
    for priority forecast commodities into artifacts/up_monthly_prices_2026.parquet as an official
    monthly clearing-price reference (never injected as synthetic daily quotes).
    """
    if not QUEUE_PATH.exists():
        return {"rows": 0}
    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    priority_items = [c for c in queue if c["commodity_name"] in PRIORITY_ARRIVAL_RANK]
    priority_items.sort(key=lambda c: PRIORITY_ARRIVAL_RANK[c["commodity_name"]])

    now = datetime.now()
    prev_month_dt = now.replace(day=1) - timedelta(days=1)
    yr, mo = prev_month_dt.year, prev_month_dt.month

    records = []
    for item in priority_items:
        cname = item["commodity_name"]
        cid = item["agmarknet_id"]
        url = (
            f"https://api.agmarknet.gov.in/v1/price-trend/wholesale-prices-monthly"
            f"?report_mode=MarketwiseAll&commodity={cid}&year={yr}&month={mo}&state=34&district=0&export=false"
        )
        data = fetch_json_with_retry(url)
        if not isinstance(data, dict) or not data.get("rows"):
            continue
        cols = data.get("data", [])
        price_col_keys = []
        for grp in cols:
            if grp.get("key") == "prices":
                price_col_keys = [c.get("key") for c in grp.get("columns", []) if c.get("key")]
        target_col = price_col_keys[0] if price_col_keys else None
        prev_col = price_col_keys[1] if len(price_col_keys) > 1 else None
        if not target_col:
            continue
        for row in data.get("rows", []):
            raw_mkt = str(row.get("market", "")).strip()
            cmkt = map_market_to_canonical(raw_mkt)
            if not cmkt:
                continue
            val = pd.to_numeric(row.get(target_col), errors="coerce")
            prev_val = pd.to_numeric(row.get(prev_col), errors="coerce") if prev_col else np.nan
            if pd.notna(val) and float(val) > 0:
                records.append({
                    "canonical_market": cmkt,
                    "raw_market": raw_mkt,
                    "commodity": cname,
                    "report_month": f"{yr}-{mo:02d}",
                    "monthly_modal_price": round(float(val), 2),
                    "prev_month_modal_price": None if pd.isna(prev_val) else round(float(prev_val), 2),
                    "source_name": "agmarknet_dmi_monthly_prices",
                })
    if records and not dry_run:
        df_m = pd.DataFrame(records).drop_duplicates(
            subset=["canonical_market", "commodity", "report_month"], keep="last"
        ).sort_values(["report_month", "canonical_market", "commodity"]).reset_index(drop=True)
        ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
        df_m.to_parquet(MONTHLY_PRICES_PARQUET, index=False)
    print(f"[DailySync] Agmarknet UP monthly prices ({yr}-{mo:02d}): {len(records)} mapped rows (dry_run={dry_run})")
    return {"rows": int(len(records)), "report_month": f"{yr}-{mo:02d}"}


def main():
    parser = argparse.ArgumentParser(description="Kisan OS Automated Daily Delta Sync")
    parser.add_argument("--dry-run", action="store_true", help="Probe live APIs without modifying parquet files")
    parser.add_argument("--max-arrival-crops", type=int, default=None, help="Limit Agmarknet delta crops (for fast testing)")
    parser.add_argument("--time-budget-sec", type=int, default=900, help="Wall-clock budget for Agmarknet delta loop")
    parser.add_argument("--lookback-months", type=int, default=2, help="Number of recent months to fetch arrivals for")
    parser.add_argument("--priority-only", action="store_true", help="Sync only core forecast PRIORITY_ARRIVAL_CROPS")
    parser.add_argument("--sync-monthly-prices", action="store_true", help="Also fetch previous-month UP wholesale prices")
    args = parser.parse_args()

    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    print(f"=== KISAN OS DAILY SYNC START (dry_run={args.dry_run}) ===")
    price_res = sync_daily_prices(dry_run=args.dry_run)
    # Sync captcha-free market_details_sp daily prices + daily arrivals for today & past 2 days
    today_dt = datetime.now().date()
    md_from = (today_dt - timedelta(days=2)).isoformat()
    md_to = today_dt.isoformat()
    try:
        market_details_res = sync_market_details_window(
            md_from, md_to, dry_run=args.dry_run, refresh=not args.dry_run
        )
    except Exception as exc:
        print(f"[DailySync] market_details_sp warning (non-fatal): {exc}")
        market_details_res = {"warning": str(exc)}
    weather_res = sync_7d_open_meteo_weather(dry_run=args.dry_run)
    arr_limit = args.max_arrival_crops if args.max_arrival_crops is not None else (6 if args.dry_run else None)
    arr_res = sync_agmarknet_arrivals(
        dry_run=args.dry_run,
        max_crops=arr_limit,
        time_budget_sec=args.time_budget_sec,
        lookback_months=args.lookback_months,
        priority_only=args.priority_only,
    )
    monthly_res = sync_agmarknet_monthly_prices(dry_run=args.dry_run) if args.sync_monthly_prices else None

    summary = {
        "dry_run": args.dry_run,
        "daily_prices": price_res,
        "market_details_daily": market_details_res,
        "agro_weather": weather_res,
        "agmarknet_arrivals": arr_res,
        **({"monthly_prices": monthly_res} if monthly_res is not None else {}),
    }
    print("=== DAILY SYNC SUMMARY ===")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
