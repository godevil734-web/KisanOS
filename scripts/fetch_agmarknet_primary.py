#!/usr/bin/env python3
"""
scripts/fetch_agmarknet_primary.py
Two-Track Primary Agmarknet 2.0 Ingestion Orchestrator for KisanOS.

Tracks:
  Track A (Monthly Gap Fill): wholesale-arrivals-monthly (2021–2026) for all UP commodities
  Track B (Weekly Full Pull): wholesale-arrivals-weekly (2021–2026, weeks 1..4) for all UP commodities

Endpoints:
  Monthly: https://api.agmarknet.gov.in/v1/price-trend/wholesale-arrivals-monthly?report_mode=MarketwiseAll&commodity=<ID>&year=<YYYY>&month=<M>&state=34&district=0&export=false
  Weekly:  https://api.agmarknet.gov.in/v1/price-trend/wholesale-arrivals-weekly?report_mode=MarketwiseAll&commodity=<ID>&year=<YYYY>&month=<M>&week=<W>&state=34&export=false

Strict Governance:
  - Preserves strictly NaN for '-' and blank arrivals (NEVER zero-fill, NEVER synthetic impute)
  - Canonical market mapping strictly via 213 approved markets (step2_4_alias_dictionary.json)
  - source_priority = 1, source_name = 'agmarknet_dmi_primary'
"""

import sys
import os
import re
import json
import time
import random
import calendar
import logging
import urllib.request
import urllib.error
import ssl
import subprocess
from collections import deque
from pathlib import Path
from datetime import datetime

import pandas as pd
import numpy as np

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger("agmarknet_primary")

PRIMARY_DIR = Path("data/arrivals_raw/primary")
JSON_MONTHLY_DIR = PRIMARY_DIR / "json"
JSON_WEEKLY_DIR = PRIMARY_DIR / "json_weekly"
PRIMARY_DIR.mkdir(parents=True, exist_ok=True)
JSON_MONTHLY_DIR.mkdir(parents=True, exist_ok=True)
JSON_WEEKLY_DIR.mkdir(parents=True, exist_ok=True)

ALIAS_DICT_PATH = (
    Path("step2_4_alias_dictionary.json")
    if Path("step2_4_alias_dictionary.json").exists()
    else Path("frontend/src/data/step2_4_alias_dictionary.json")
)
QUEUE_PATH = Path("artifacts/queued_up_commodities.json")

HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://agmarknet.gov.in",
    "Referer": "https://agmarknet.gov.in/",
    "User-Agent": "Mozilla/5.0 (Linux; Android 16; Pixel 10) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/157.0.0.0 Mobile Safari/537.36"
}

YEARS = [2021, 2022, 2023, 2024, 2025, 2026]

# Load canonical aliases (Read-Only)
norm_to_canonical = {}
canon_to_district = {}
if ALIAS_DICT_PATH.exists():
    with open(ALIAS_DICT_PATH, "r", encoding="utf-8") as f:
        alias_data = json.load(f)
    for p in alias_data["approved_pairs"]:
        cid = p["canonical_market"]
        canon_to_district[cid] = p["district"]
        for alias in [p["raw_alias"], p["raw_market_late"]]:
            norm_to_canonical[alias.strip().lower()] = cid
            stripped = alias.replace(" APMC", "").replace(" apmc", "").strip().lower()
            if stripped not in norm_to_canonical:
                norm_to_canonical[stripped] = cid

def map_market_to_canonical(mkt_name: str):
    if not mkt_name or pd.isna(mkt_name):
        return None
    k = str(mkt_name).strip().lower()
    if k in norm_to_canonical:
        return norm_to_canonical[k]
    return norm_to_canonical.get(k.replace(" apmc", "").strip())

_REQ_WINDOW = deque(maxlen=34)
_MIN_INTERVAL_SEC = 1.65


def _pace_request():
    """Enforce <= 34 requests per 60s with smooth spacing + jitter to prevent HTTP 429."""
    now = time.monotonic()
    if _REQ_WINDOW:
        since_last = now - _REQ_WINDOW[-1]
        if since_last < _MIN_INTERVAL_SEC:
            time.sleep((_MIN_INTERVAL_SEC - since_last) + random.uniform(0.05, 0.20))
            now = time.monotonic()
    if len(_REQ_WINDOW) == _REQ_WINDOW.maxlen:
        window_span = now - _REQ_WINDOW[0]
        if window_span < 60.5:
            time.sleep((60.5 - window_span) + random.uniform(0.05, 0.25))
    _REQ_WINDOW.append(time.monotonic())


def fetch_json_with_retry(url: str, max_retries: int = 5):
    ctx = ssl.create_default_context()
    req = urllib.request.Request(url, headers=HEADERS)
    for attempt in range(1, max_retries + 1):
        _pace_request()
        try:
            with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data
        except urllib.error.HTTPError as e:
            if e.code == 429:
                retry_after = e.headers.get("Retry-After") if e.headers else None
                wait_sec = float(retry_after) if (retry_after and retry_after.isdigit()) else (15 * attempt)
                logger.warning("HTTP 429 for %s (attempt %d/%d). Sleeping %.1fs...", url, attempt, max_retries, wait_sec)
                time.sleep(wait_sec + random.uniform(0.2, 0.8))
            elif e.code == 400:
                # E.g. week 5 or invalid parameter
                return None
            else:
                logger.warning("HTTP %d for %s (attempt %d/%d). Sleeping 5s...", e.code, url, attempt, max_retries)
                time.sleep(5.0)
        except Exception as e:
            logger.warning("Network error (attempt %d/%d): %s. Sleeping 5s...", attempt, max_retries, repr(e))
            time.sleep(5.0)
    return None

def parse_arrivals_table(data: dict, crop_name: str, obs_date: str, col_index: int = 0):
    """
    Parse monthly or weekly table response.
    Target arrival column is data['data'][1]['columns'][col_index]['key'].
    Strict NA policy: '-' or null or empty string is strictly NaN.
    """
    if not data or not isinstance(data, dict):
        return []
    rows = data.get("rows", [])
    if not rows:
        return []
    try:
        cols = data["data"][1]["columns"]
        if col_index >= len(cols):
            return []
        target_col = cols[col_index]["key"]
    except (KeyError, IndexError):
        return []
        
    parsed = []
    for r in rows:
        mkt_raw = r.get("market")
        if not mkt_raw:
            continue
        cmkt = map_market_to_canonical(mkt_raw)
        if not cmkt:
            continue
        raw_val = r.get(target_col)
        if raw_val is None or raw_val == "-" or str(raw_val).strip() == "":
            qty_tonnes = np.nan
        else:
            try:
                num = float(str(raw_val).replace(",", "").strip())
                qty_tonnes = num if num >= 0 else np.nan
            except (ValueError, TypeError):
                qty_tonnes = np.nan
                
        # Only retain non-null arrival quantities
        if pd.notna(qty_tonnes):
            parsed.append({
                "observation_date": obs_date,
                "market": mkt_raw,
                "canonical_market": cmkt,
                "district": canon_to_district.get(cmkt, ""),
                "commodity": crop_name,
                "variety": np.nan,
                "arrival_quantity_tonnes": qty_tonnes,
                "raw_arrival_value": qty_tonnes,
                "raw_arrival_unit": "Tonnes",
                "source_name": "agmarknet_dmi_primary",
                "published_at": f"{obs_date}T18:00:00+05:30"
            })
    return parsed

def get_weekly_date(year: int, month: int, week: int) -> str:
    if week == 1:
        return f"{year}-{month:02d}-08"
    elif week == 2:
        return f"{year}-{month:02d}-15"
    elif week == 3:
        return f"{year}-{month:02d}-23"
    elif week == 4:
        last_day = calendar.monthrange(year, month)[1]
        return f"{year}-{month:02d}-{last_day:02d}"
    else:
        last_day = calendar.monthrange(year, month)[1]
        return f"{year}-{month:02d}-{last_day:02d}"

def sanitize_crop_name(crop_name: str) -> str:
    """Sanitize commodity names so characters like '/' never create invalid subdirectories."""
    return re.sub(r'[\\/:*?"<>|]+', "_", str(crop_name)).strip()


def load_or_fetch_slice(json_file: Path, url: str) -> tuple[dict | None, int]:
    """Load cached JSON slice if valid; otherwise fetch from Agmarknet 2.0 and checkpoint."""
    if json_file.exists() and json_file.stat().st_size > 2:
        try:
            content = json.loads(json_file.read_text(encoding="utf-8"))
            if isinstance(content, dict) and "rows" in content:
                return content, 0
        except Exception:
            pass

    data = fetch_json_with_retry(url)
    if isinstance(data, dict) and "rows" in data:
        json_file.parent.mkdir(parents=True, exist_ok=True)
        json_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data, 1


def fetch_weekly_month(cname: str, safe_crop: str, cid: int, year: int, month: int) -> tuple[list[dict], int]:
    """
    Fetch weeks 1..4 of (year, month) in 2 HTTP requests using paired week responses
    (wk=2 returns wk=2 & wk=1; wk=4 returns wk=4 & wk=3). Falls back to direct prev_wk fetch if empty.
    """
    recs = []
    calls = 0
    for wk_call, prev_wk in ((2, 1), (4, 3)):
        curr_file = JSON_WEEKLY_DIR / f"agmarknet_weekly_{safe_crop}_{year}_{month:02d}_wk{wk_call}.json"
        prev_file = JSON_WEEKLY_DIR / f"agmarknet_weekly_{safe_crop}_{year}_{month:02d}_wk{prev_wk}.json"
        curr_url = (
            f"https://api.agmarknet.gov.in/v1/price-trend/wholesale-arrivals-weekly"
            f"?report_mode=MarketwiseAll&commodity={cid}&year={year}&month={month}&week={wk_call}&state=34&export=false"
        )
        prev_url = (
            f"https://api.agmarknet.gov.in/v1/price-trend/wholesale-arrivals-weekly"
            f"?report_mode=MarketwiseAll&commodity={cid}&year={year}&month={month}&week={prev_wk}&state=34&export=false"
        )
        curr_data, made = load_or_fetch_slice(curr_file, curr_url)
        calls += made
        recs.extend(parse_arrivals_table(curr_data, cname, get_weekly_date(year, month, wk_call), col_index=0))

        if prev_file.exists() and prev_file.stat().st_size > 2:
            prev_data, prev_made = load_or_fetch_slice(prev_file, prev_url)
            calls += prev_made
            recs.extend(parse_arrivals_table(prev_data, cname, get_weekly_date(year, month, prev_wk), col_index=0))
        elif curr_data and curr_data.get("rows"):
            recs.extend(parse_arrivals_table(curr_data, cname, get_weekly_date(year, month, prev_wk), col_index=1))
        else:
            prev_data, prev_made = load_or_fetch_slice(prev_file, prev_url)
            calls += prev_made
            recs.extend(parse_arrivals_table(prev_data, cname, get_weekly_date(year, month, prev_wk), col_index=0))
    return recs, calls


def run_extraction():
    logger.info("=== Starting KisanOS Agmarknet 2.0 Ingestion Pipeline ===")
    if not QUEUE_PATH.exists():
        logger.error("Commodity queue %s not found!", QUEUE_PATH)
        return
        
    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    logger.info("Loaded %d commodities from queue.", len(queue))
    
    # Strictly UP-only commodities (state=34, ml_rows > 0 from kisan_os_ml_ready.parquet)
    prio_cids = {1, 24, 23, 65, 73, 3}
    prio_crops = [c for c in queue if c["agmarknet_id"] in prio_cids]
    ml_remaining = [c for c in queue if c["ml_rows"] > 0 and c["agmarknet_id"] not in prio_cids]
    
    logger.info("UP-only queue: %d Priority crops + %d Active UP ML crops (skipping 452 non-UP catalog crops).",
                len(prio_crops), len(ml_remaining))
    
    # Master records accumulators
    master_monthly_csv = PRIMARY_DIR / "agmarknet_monthly_all_crops_2021_2026.csv"
    master_weekly_csv = PRIMARY_DIR / "agmarknet_weekly_all_crops_2021_2026.csv"
    
    monthly_recs = []
    if master_monthly_csv.exists():
        try:
            m_df = pd.read_csv(master_monthly_csv)
            monthly_recs = m_df.to_dict("records")
            logger.info("Loaded %d existing records from master monthly CSV.", len(monthly_recs))
        except Exception as e:
            logger.warning("Could not read existing master monthly CSV: %s", e)
            
    weekly_recs = []
    if master_weekly_csv.exists():
        try:
            w_df = pd.read_csv(master_weekly_csv)
            weekly_recs = w_df.to_dict("records")
            logger.info("Loaded %d existing records from master weekly CSV.", len(weekly_recs))
        except Exception as e:
            logger.warning("Could not read existing master weekly CSV: %s", e)
            
    # Track B: Weekly for Priority 6 crops first
    logger.info("--- Phase 1: Track B (Weekly Pull for 6 Priority Crops) ---")
    calls_made = 0
    t0 = time.time()
    
    for item in prio_crops:
        cname = item["commodity_name"]
        safe_crop = sanitize_crop_name(cname)
        cid = item["agmarknet_id"]
        c_weekly = []
        new_calls_crop = 0
        for year in YEARS:
            max_m = 11 if year == 2026 else 12
            for month in range(1, max_m + 1):
                recs, made = fetch_weekly_month(cname, safe_crop, cid, year, month)
                calls_made += made
                new_calls_crop += made
                c_weekly.extend(recs)
        logger.info("Finished Weekly for %s: %d non-null arrival records (new calls: %d, total calls: %d)", cname, len(c_weekly), new_calls_crop, calls_made)
        weekly_recs.extend(c_weekly)
        
        # Save checkpoint to master weekly CSV only if new calls were made or file missing
        if weekly_recs and (new_calls_crop > 0 or not master_weekly_csv.exists()):
            w_df = pd.DataFrame(weekly_recs).drop_duplicates(subset=["observation_date", "canonical_market", "commodity"])
            w_df.to_csv(master_weekly_csv, index=False)
            logger.info("Updated %s: %d total weekly records.", master_weekly_csv, len(w_df))
            
    # Phase 2: Track A (Monthly Gap Fill for Remaining UP ML Crops ONLY)
    full_remaining = ml_remaining
    logger.info("--- Phase 2: Track A (Monthly Gap Fill for %d UP ML Crops) ---", len(full_remaining))
    dirty_monthly = False
    for idx, item in enumerate(full_remaining, 1):
        cname = item["commodity_name"]
        safe_crop = sanitize_crop_name(cname)
        cid = item["agmarknet_id"]
        c_monthly = []
        new_calls_crop = 0
        for year in YEARS:
            max_m = 11 if year == 2026 else 12
            for month in range(1, max_m + 1):
                json_file = JSON_MONTHLY_DIR / f"agmarknet_monthly_{safe_crop}_{year}_{month:02d}.json"
                url = (
                    f"https://api.agmarknet.gov.in/v1/price-trend/wholesale-arrivals-monthly"
                    f"?report_mode=MarketwiseAll&commodity={cid}&year={year}&month={month}&state=34&district=0&export=false"
                )
                data, made = load_or_fetch_slice(json_file, url)
                calls_made += made
                new_calls_crop += made
                obs_dt = f"{year}-{month:02d}-01"
                c_monthly.extend(parse_arrivals_table(data, cname, obs_dt))
        logger.info("[%d/%d] Monthly %s complete: %d records (new calls: %d, total calls: %d)", idx, len(full_remaining), cname, len(c_monthly), new_calls_crop, calls_made)
        if new_calls_crop > 0 and c_monthly:
            dirty_monthly = True
        monthly_recs.extend(c_monthly)
        
        if idx % 5 == 0 and dirty_monthly and monthly_recs:
            m_df = pd.DataFrame(monthly_recs).drop_duplicates(subset=["observation_date", "canonical_market", "commodity"])
            m_df.to_csv(master_monthly_csv, index=False)
            dirty_monthly = False
            logger.info("Checkpoint saved: %s (%d rows). Triggering build_up_arrivals...", master_monthly_csv, len(m_df))
            subprocess.run(["python3", "scripts/build_up_arrivals.py"], capture_output=True)

    # Active (commodity, YYYY-MM) pairs observed in UP Monthly data (skips off-season / zero-UP months)
    active_up_months = set()
    for rec in monthly_recs:
        c_val = rec.get("commodity")
        d_val = str(rec.get("observation_date", ""))[:7]
        if c_val and len(d_val) == 7:
            active_up_months.add((c_val, d_val))
    logger.info("Active UP (commodity, month) pairs from Monthly scan: %d", len(active_up_months))

    # Final Phase: Track B (Weekly Pull for Active UP ML Crops ONLY)
    active_weekly_queue = [
        item for item in full_remaining
        if any(c == item["commodity_name"] for c, _ in active_up_months)
    ]
    logger.info("--- Phase 3: Track B (Weekly Pull for %d Active UP ML Crops) ---", len(active_weekly_queue))
    dirty_weekly = False
    for idx, item in enumerate(active_weekly_queue, 1):
        cname = item["commodity_name"]
        safe_crop = sanitize_crop_name(cname)
        cid = item["agmarknet_id"]
        c_weekly = []
        new_calls_crop = 0
        for year in YEARS:
            max_m = 11 if year == 2026 else 12
            for month in range(1, max_m + 1):
                ym = f"{year}-{month:02d}"
                if (cname, ym) not in active_up_months:
                    continue
                recs, made = fetch_weekly_month(cname, safe_crop, cid, year, month)
                calls_made += made
                new_calls_crop += made
                c_weekly.extend(recs)
        logger.info("[%d/%d] Weekly %s complete: %d records (new calls: %d, total calls: %d)", idx, len(active_weekly_queue), cname, len(c_weekly), new_calls_crop, calls_made)
        if new_calls_crop > 0 and c_weekly:
            dirty_weekly = True
        weekly_recs.extend(c_weekly)
        
        if idx % 3 == 0 and dirty_weekly and weekly_recs:
            w_df = pd.DataFrame(weekly_recs).drop_duplicates(subset=["observation_date", "canonical_market", "commodity"])
            w_df.to_csv(master_weekly_csv, index=False)
            dirty_weekly = False
            logger.info("Checkpoint saved: %s (%d rows). Triggering build_up_arrivals...", master_weekly_csv, len(w_df))
            subprocess.run(["python3", "scripts/build_up_arrivals.py"], capture_output=True)

    # Final consolidation
    if monthly_recs:
        m_df = pd.DataFrame(monthly_recs).drop_duplicates(subset=["observation_date", "canonical_market", "commodity"])
        m_df.to_csv(master_monthly_csv, index=False)
    if weekly_recs:
        w_df = pd.DataFrame(weekly_recs).drop_duplicates(subset=["observation_date", "canonical_market", "commodity"])
        w_df.to_csv(master_weekly_csv, index=False)
        
    logger.info("All tracks complete! Triggering final build_up_arrivals.py...")
    subprocess.run(["python3", "scripts/build_up_arrivals.py"])
    logger.info("Pipeline execution successfully completed in %.2fs", time.time() - t0)

if __name__ == "__main__":
    run_extraction()
