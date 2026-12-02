#!/usr/bin/env python3
"""
Step 3 (Exp C) — Priority-Merged Unified UP Mandi Arrivals Ingestion & Normalization
Builds artifacts/up_mandi_arrivals.parquet from:
1. Primary Government Source (source_priority = 1, 'agmarknet_dmi_primary'):
   - Raw market-level exports in data/arrivals_raw/primary/ (CSV/Excel)
   - Quarantines state-aggregated files lacking a Market/Mandi column
2. Secondary Fallback Source (source_priority = 2, 'ceda_agmarknet_arrival'):
   - artifacts/up_mandi_arrivals_ceda.parquet (populated by background fetcher PID 10121)
   - Cached chunks in artifacts/ceda_arrivals_cache/

Strict Governance & Quality Rules:
  - Strict 11-column schema
  - Maps strictly to 213 approved canonical markets only (read-only governance)
  - Strict NA policy (missing = NaN; never 0-fill, mean-impute, or forward-fill)
  - Deduplication: source_priority = 1 strictly overrides source_priority = 2
"""

import sys
import json
import shutil
import logging
from pathlib import Path

import numpy as np
import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("build_up_arrivals")

PRIMARY_DIR = Path("data/arrivals_raw/primary")
RAW_ROOT_DIR = Path("data/arrivals_raw")
QUARANTINE_DIR = Path("data/arrivals_raw/quarantine")
PRIMARY_DIR.mkdir(parents=True, exist_ok=True)
QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)

ALIAS_DICT_PATH = Path("step2_4_alias_dictionary.json")
CEDA_PARQUET = Path("artifacts/up_mandi_arrivals_ceda.parquet")
CACHE_DIR = Path("artifacts/ceda_arrivals_cache")
OUT_PARQUET = Path("artifacts/up_mandi_arrivals.parquet")

# 1. Load 213 Canonical Market Lookup (Read-Only)
norm_to_canonical = {}
canon_to_district = {}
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

def normalize_unit_to_tonnes(val, unit_str):
    if pd.isna(val):
        return np.nan, np.nan, None
    try:
        num = float(str(val).replace(",", "").strip())
    except Exception:
        return np.nan, np.nan, None
    if num < 0:
        return np.nan, np.nan, None
    u = str(unit_str or "Tonnes").strip().lower()
    if "quintal" in u or u in {"qtl", "q"}:
        return num * 0.1, num, "Quintals"
    if "kg" in u:
        return num * 0.001, num, "Kg"
    return num, num, "Tonnes"

primary_frames = []
secondary_frames = []

# 2. Ingest Primary Files (source_priority = 1) from data/arrivals_raw/primary/ and data/arrivals_raw/
primary_files = []
master_monthly = PRIMARY_DIR / "agmarknet_monthly_all_crops_2021_2026.csv"
master_weekly = PRIMARY_DIR / "agmarknet_weekly_all_crops_2021_2026.csv"

if master_monthly.exists():
    primary_files.append(master_monthly)
if master_weekly.exists():
    primary_files.append(master_weekly)

# Include any other CSVs in PRIMARY_DIR (excluding individual crop exports that roll up into master)
for pf in sorted(PRIMARY_DIR.glob("*.csv")) + sorted(PRIMARY_DIR.glob("*.xlsx")):
    if pf not in {master_monthly, master_weekly}:
        if not pf.name.startswith("agmarknet_monthly_") and not pf.name.startswith("agmarknet_weekly_"):
            primary_files.append(pf)

if not master_monthly.exists():
    for pf in sorted(PRIMARY_DIR.glob("agmarknet_monthly_*.csv")):
        primary_files.append(pf)
if not master_weekly.exists():
    for pf in sorted(PRIMARY_DIR.glob("agmarknet_weekly_*.csv")):
        primary_files.append(pf)

# Check root arrivals_raw for non-directory files
for rf in RAW_ROOT_DIR.glob("*.*"):
    if rf.is_file() and rf.suffix.lower() in {".csv", ".xlsx", ".xls"}:
        primary_files.append(rf)

logger.info("Found %d candidate primary arrival files.", len(primary_files))

for pf in primary_files:
    try:
        df_raw = pd.read_csv(pf) if pf.suffix.lower() == ".csv" else pd.read_excel(pf)
        col_map = {c.lower().strip(): c for c in df_raw.columns}
        
        mkt_col = col_map.get("market") or col_map.get("market_name") or col_map.get("mandi") or col_map.get("centre")
        crop_col = col_map.get("commodity") or col_map.get("commodity_name") or col_map.get("crop")
        dt_col = col_map.get("observation_date") or col_map.get("arrival_date") or col_map.get("date")
        arr_col = col_map.get("arrival_quantity_tonnes") or col_map.get("arrivals") or col_map.get("quantity") or col_map.get("arrival_tonnes")
        unit_col = col_map.get("raw_arrival_unit") or col_map.get("unit") or col_map.get("arrivalsunit")
        var_col = col_map.get("variety")
        
        # Check for market column: if missing, quarantine immediately!
        if not mkt_col:
            q_dest = QUARANTINE_DIR / pf.name
            logger.warning("QUARANTINE: File %s lacks market-level detail (state-aggregated). Quarantining to %s", pf.name, q_dest)
            shutil.move(str(pf), str(q_dest))
            continue
            
        if not (crop_col and dt_col and arr_col):
            logger.warning("SKIP: File %s missing essential columns (crop/date/arrival). Skipping.", pf.name)
            continue
            
        recs = []
        for _, row in df_raw.iterrows():
            cmkt = map_market_to_canonical(row[mkt_col])
            if not cmkt:
                continue
            qty_t, raw_v, norm_u = normalize_unit_to_tonnes(row[arr_col], row[unit_col] if unit_col else "Tonnes")
            if pd.isna(qty_t):
                continue
            raw_dt_str = str(row[dt_col]).strip()
            if raw_dt_str.startswith("20") and "-" in raw_dt_str:
                obs_dt = pd.to_datetime(raw_dt_str, format="%Y-%m-%d", errors="coerce")
            else:
                obs_dt = pd.to_datetime(raw_dt_str, dayfirst=True, errors="coerce")
            if pd.isna(obs_dt):
                continue
            dt_str = obs_dt.strftime("%Y-%m-%d")
            recs.append({
                "observation_date": dt_str,
                "state": "Uttar Pradesh",
                "district": canon_to_district.get(cmkt, ""),
                "canonical_market": cmkt,
                "commodity": str(row[crop_col]).strip(),
                "variety": str(row[var_col]).strip() if var_col and pd.notna(row[var_col]) else np.nan,
                "arrival_quantity_tonnes": float(qty_t),
                "raw_arrival_value": float(raw_v),
                "raw_arrival_unit": norm_u,
                "source_name": "agmarknet_dmi_primary",
                "published_at": f"{dt_str}T18:00:00+05:30",
                "source_priority": 1,
            })
        if recs:
            logger.info("Parsed %d canonical arrival rows from primary file %s", len(recs), pf.name)
            primary_frames.append(pd.DataFrame(recs))
    except Exception as e:
        logger.error("Error parsing primary file %s: %s", pf.name, repr(e))

# 3. Ingest Secondary CEDA Parquet (source_priority = 2)
if CEDA_PARQUET.exists():
    try:
        ceda_df = pd.read_parquet(CEDA_PARQUET)
        logger.info("Loaded %d rows from secondary CEDA cache: %s", len(ceda_df), CEDA_PARQUET)
        ceda_df["source_priority"] = 2
        secondary_frames.append(ceda_df)
    except Exception as e:
        logger.error("Error reading %s: %s", CEDA_PARQUET, repr(e))

# Combine and deduplicate
all_data = []
if primary_frames:
    all_data.extend(primary_frames)
if secondary_frames:
    all_data.extend(secondary_frames)

if not all_data:
    raise RuntimeError("No arrival data available from either primary or secondary sources!")

unified_df = pd.concat(all_data, ignore_index=True)

# Standardize commodity names to match kisan_os_ml_ready canonical names
crop_normalization = {
    "potato": "Potato",
    "onion": "Onion",
    "tomato": "Tomato",
    "wheat": "Wheat",
    "rice": "Rice",
    "green chilli": "Green Chilli",
    "paddy(dhan)(common)": "Rice",
}
unified_df["commodity"] = unified_df["commodity"].apply(
    lambda c: crop_normalization.get(str(c).strip().lower(), str(c).strip())
)

# Deduplicate preferring source_priority = 1 over source_priority = 2
# Sort by source_priority ascending so priority 1 comes first
unified_df = unified_df.sort_values(
    ["observation_date", "canonical_market", "commodity", "source_priority"]
).reset_index(drop=True)

# Drop duplicates on key (observation_date, canonical_market, commodity) keeping the first (priority 1)
deduped_df = unified_df.drop_duplicates(
    subset=["observation_date", "canonical_market", "commodity"],
    keep="first"
).copy()

deduped_df = deduped_df.drop(columns=["source_priority"])

# Sort final table
deduped_df = deduped_df.sort_values(["observation_date", "canonical_market", "commodity"]).reset_index(drop=True)
deduped_df["variety"] = deduped_df["variety"].astype("object")
deduped_df["arrival_quantity_tonnes"] = deduped_df["arrival_quantity_tonnes"].astype("float64")
deduped_df["raw_arrival_value"] = deduped_df["raw_arrival_value"].astype("float64")

# Strict NA policy validation
assert deduped_df["arrival_quantity_tonnes"].notna().sum() > 0, "No valid arrivals found!"
assert not (deduped_df["arrival_quantity_tonnes"] < 0).any(), "Negative arrivals detected!"

# Save priority-merged canonical table
deduped_df.to_parquet(OUT_PARQUET, index=False)

logger.info("=== PRIORITY-MERGED PARQUET SAVED: %s ===", OUT_PARQUET)
logger.info("Total rows: %d", len(deduped_df))
logger.info("Date range: %s to %s", deduped_df["observation_date"].min(), deduped_df["observation_date"].max())
logger.info("Canonical markets covered: %d / 213", deduped_df["canonical_market"].nunique())
logger.info("Districts covered: %d / 75", deduped_df["district"].nunique())
logger.info("Sources breakdown:\n%s", deduped_df["source_name"].value_counts().to_string())
logger.info("Crops breakdown:\n%s", deduped_df["commodity"].value_counts().to_string())
logger.info("Years breakdown:\n%s", deduped_df.assign(yr=deduped_df["observation_date"].str[:4]).groupby("yr").size().to_string())
