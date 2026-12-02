#!/usr/bin/env python3
"""
Step 3 (Exp C) — Polite, Rate-Limit-Safe CEDA Ashoka Arrival Quantity Fetcher
Saves to artifacts/up_mandi_arrivals.parquet matching the exact 11-column schema.
- Sequential polite requests (zero 429 bursts; automatic 45s cooldown on 429)
- Incremental per-month parquet checkpointing in artifacts/ceda_arrivals_cache/
- Strictly read-only on governance and kisan_os_ml_ready.* files
"""

import calendar
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ENV_PATH = Path("backend/.env")
ALIAS_DICT_PATH = Path("step2_4_alias_dictionary.json")
CACHE_DIR = Path("artifacts/ceda_arrivals_cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)
MARKETS_CACHE = CACHE_DIR / "up_markets_map.json"
OUT_PARQUET = Path("artifacts/up_mandi_arrivals.parquet")

# High-impact UP crops for Step 3 (Exp C)
TARGET_COMMODITIES = [
    "Wheat",
    "Potato",
    "Onion",
    "Tomato",
]

def load_ceda_key() -> str:
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s.startswith("CEDA_API_KEY="):
                return s.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("CEDA_API_KEY not found in backend/.env")

API_KEY = load_ceda_key()
HEADERS = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json",
    "User-Agent": "KisanOS/1.0",
}

def api_request(method: str, endpoint: str, payload: dict = None, timeout: int = 35):
    url = f"https://api.ceda.ashoka.edu.in/v1{endpoint}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    for attempt in range(6):
        req = urllib.request.Request(url, data=data, headers=HEADERS, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())["output"]
        except urllib.error.HTTPError as e:
            if e.code == 429:
                wait_s = 45 + 15 * attempt
                print(f"    [429 Rate Limit] Cooling down {wait_s}s...")
                time.sleep(wait_s)
            else:
                print(f"    [HTTP {e.code}] Retry {attempt + 1}/6...")
                time.sleep(4 * (attempt + 1))
        except Exception as e:
            print(f"    [Network/Timeout: {e}] Retry {attempt + 1}/6...")
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"{method} {endpoint} failed after 6 retries")

# 1. Load 213 canonical market alias lookup
with open(ALIAS_DICT_PATH, "r", encoding="utf-8") as f:
    alias_data = json.load(f)

norm_to_canonical = {}
canon_to_district = {}
for p in alias_data["approved_pairs"]:
    cid = p["canonical_market"]
    canon_to_district[cid] = p["district"]
    for alias in [p["raw_alias"], p["raw_market_late"]]:
        norm_to_canonical[alias.strip().lower()] = cid
        stripped = alias.replace(" APMC", "").replace(" apmc", "").strip().lower()
        if stripped not in norm_to_canonical:
            norm_to_canonical[stripped] = cid

def map_market_to_canonical(mkt_name: str):
    if not mkt_name:
        return None
    k = mkt_name.strip().lower()
    if k in norm_to_canonical:
        return norm_to_canonical[k]
    k_strip = k.replace(" apmc", "").strip()
    return norm_to_canonical.get(k_strip)

# 2. Fetch UP Geographies & Commodities
print("Fetching CEDA geographies & commodities...")
geo_data = api_request("GET", "/agmarknet/geographies")["data"]
up_geos = [g for g in geo_data if g["census_state_id"] == 9]
up_dist_ids = [g["census_district_id"] for g in up_geos]
dist_id_to_name = {g["census_district_id"]: g["census_district_name"] for g in up_geos}
print(f"UP districts in CEDA: {len(up_dist_ids)}")

comm_data = api_request("GET", "/agmarknet/commodities")["data"]
comm_name_to_id = {c["commodity_name"].strip(): c["commodity_id"] for c in comm_data}

# 3. Fetch & cache UP market_id -> market_name dictionary once
if MARKETS_CACHE.exists():
    with open(MARKETS_CACHE, "r", encoding="utf-8") as f:
        market_id_to_name = {int(k): v for k, v in json.load(f).items()}
    print(f"Loaded {len(market_id_to_name)} cached UP markets from {MARKETS_CACHE}.")
else:
    print("Building UP market_id -> market_name dictionary (71 districts, polite 1.5s spacing)...")
    market_id_to_name = {}
    for idx, d_id in enumerate(up_dist_ids, 1):
        for cid_probe in [1, 24]:  # Wheat & Potato cover virtually all UP mandis
            out = api_request(
                "POST",
                "/agmarknet/markets",
                {"commodity_id": cid_probe, "state_id": 9, "district_id": d_id, "indicator": "quantity"},
                timeout=20,
            )
            for m in out.get("data", []):
                market_id_to_name[int(m["market_id"])] = m["market_name"]
            time.sleep(1.5)
        if idx % 15 == 0 or idx == len(up_dist_ids):
            print(f"  Markets mapped: {idx}/{len(up_dist_ids)} districts ({len(market_id_to_name)} unique markets)")
    with open(MARKETS_CACHE, "w", encoding="utf-8") as f:
        json.dump(market_id_to_name, f, indent=2)

# 4. Monthly chunks (2021-01 to 2025-10)
month_chunks = []
for yr in range(2021, 2026):
    max_m = 10 if yr == 2025 else 12
    for mo in range(1, max_m + 1):
        last_day = calendar.monthrange(yr, mo)[1]
        month_chunks.append((yr, mo, f"{yr:04d}-{mo:02d}-01", f"{yr:04d}-{mo:02d}-{last_day:02d}"))

print(f"Prepared {len(month_chunks)} monthly chunks per commodity.")

all_frames = []
for crop in TARGET_COMMODITIES:
    cid = comm_name_to_id.get(crop)
    if cid is None:
        print(f"WARNING: '{crop}' not found in CEDA commodities!")
        continue

    safe_name = crop.replace("/", "_").replace("(", "_").replace(")", "_").replace(" ", "_")
    crop_combined_cache = CACHE_DIR / f"{safe_name}_ALL.parquet"
    if crop_combined_cache.exists():
        print(f"[CACHE HIT] {crop}: {crop_combined_cache}")
        all_frames.append(pd.read_parquet(crop_combined_cache))
        continue

    print(f"\nFetching 58 months for {crop} (commodity_id={cid})...")
    crop_records = []
    for idx, (yr, mo, fd, td) in enumerate(month_chunks, 1):
        m_cache = CACHE_DIR / f"{safe_name}_{yr:04d}_{mo:02d}.parquet"
        if m_cache.exists():
            mdf = pd.read_parquet(m_cache)
            if len(mdf) > 0:
                crop_records.append(mdf)
            continue

        out = api_request(
            "POST",
            "/agmarknet/quantities",
            {
                "commodity_id": cid,
                "state_id": 9,
                "district_id": up_dist_ids,
                "from_date": fd,
                "to_date": td,
            },
            timeout=35,
        )
        rows = out.get("data", [])
        recs = []
        for r in rows:
            mkt_raw = market_id_to_name.get(int(r["market_id"]), "")
            canon_mkt = map_market_to_canonical(mkt_raw)
            if not canon_mkt:
                continue
            qty = r.get("quantity")
            if qty is None:
                continue
            obs_dt = str(r["date"])[:10]
            recs.append({
                "observation_date": obs_dt,
                "state": "Uttar Pradesh",
                "district": canon_to_district.get(canon_mkt, dist_id_to_name.get(r["census_district_id"], "")),
                "canonical_market": canon_mkt,
                "commodity": crop,
                "variety": np.nan,
                "arrival_quantity_tonnes": float(qty),
                "raw_arrival_value": float(qty),
                "raw_arrival_unit": "Tonnes",
                "source_name": "ceda_agmarknet_arrival",
                "published_at": f"{obs_dt}T18:00:00+05:30",
            })
        mdf = pd.DataFrame(recs)
        mdf.to_parquet(m_cache, index=False)
        if len(mdf) > 0:
            crop_records.append(mdf)
        if idx % 12 == 0 or idx == len(month_chunks):
            print(f"  {crop}: {idx}/{len(month_chunks)} months processed")
        time.sleep(1.5)

    if crop_records:
        cdf = pd.concat(crop_records, ignore_index=True).drop_duplicates(
            subset=["observation_date", "canonical_market", "commodity"]
        ).reset_index(drop=True)
        cdf.to_parquet(crop_combined_cache, index=False)
        all_frames.append(cdf)
        print(f"  Saved {len(cdf):,} canonical rows for {crop}.")

if all_frames:
    final_df = pd.concat(all_frames, ignore_index=True)
    final_df = final_df.sort_values(["observation_date", "canonical_market", "commodity"]).reset_index(drop=True)
    final_df["variety"] = final_df["variety"].astype("object")
    final_df["arrival_quantity_tonnes"] = final_df["arrival_quantity_tonnes"].astype("float64")
    final_df["raw_arrival_value"] = final_df["raw_arrival_value"].astype("float64")
    final_df.to_parquet(OUT_PARQUET, index=False)

    print(f"\n=== SAVED {OUT_PARQUET} ===")
    print(f"Total rows: {len(final_df):,}")
    print(f"Date range: {final_df['observation_date'].min()} to {final_df['observation_date'].max()}")
    print(f"Unique canonical markets: {final_df['canonical_market'].nunique()} / 213")
    print(f"Unique districts: {final_df['district'].nunique()}")
    print(f"Commodities: {final_df['commodity'].value_counts().to_dict()}")
    print(f"Non-null arrival_quantity_tonnes: {final_df['arrival_quantity_tonnes'].notna().sum():,} (100.0%)")
