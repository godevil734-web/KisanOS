#!/usr/bin/env python3
"""
Universal Quota-Safe Multi-Crop UP Mandi Arrival Fetcher (CEDA API)
- Pulls all major UP crops across 2021-01 to 2025-10 in 1-month UP-wide batches.
- Respects CEDA's 40 req/hr limit cleanly (stops at RateLimit-Remaining <= 1).
- Checkpoints every (crop, month) to artifacts/ceda_arrivals_cache/.
- Automatically rebuilds artifacts/up_mandi_arrivals.parquet after every run.
"""

import argparse
import calendar
import glob
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ENV_PATH = Path("backend/.env")
ALIAS_DICT_PATH = Path("step2_4_alias_dictionary.json")
ML_READY_PATH = Path("kisan_os_ml_ready.parquet")
CACHE_DIR = Path("artifacts/ceda_arrivals_cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)
OUT_PARQUET = Path("artifacts/up_mandi_arrivals_ceda.parquet")

# Priority order: load all 104 volume-ordered matched crops if available, else top 12
MATCHED_CROPS_PATH = CACHE_DIR / "matched_crops_ordered.json"
if MATCHED_CROPS_PATH.exists():
    PRIORITY_CROPS = json.loads(MATCHED_CROPS_PATH.read_text(encoding="utf-8"))
else:
    PRIORITY_CROPS = [
        "Wheat", "Potato", "Tomato", "Onion", "Rice", "Paddy(Dhan)(Common)",
        "Mustard", "Green Chilli", "Bengal Gram(Gram)(Whole)", "Maize",
        "Bajra(Pearl Millet/Cumbu)", "Arhar (Tur/Red Gram)(Whole)",
    ]

def load_ceda_key() -> str:
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s.startswith("CEDA_API_KEY="):
                return s.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("CEDA_API_KEY not found in backend/.env")

def rebuild_parquet():
    """Rebuild artifacts/up_mandi_arrivals.parquet from all cached raw_*.parquet files."""
    with open(ALIAS_DICT_PATH, "r", encoding="utf-8") as f:
        alias_data = json.load(f)
    canon_to_district = {p["canonical_market"]: p["district"] for p in alias_data["approved_pairs"]}

    ml = pd.read_parquet(ML_READY_PATH, columns=["district", "canonical_market", "commodity", "observation_date"])
    ml_w = ml[(ml["commodity"] == "Wheat") & (ml["observation_date"] >= "2024-01-01") & (ml["observation_date"] <= "2025-10-30")]
    canon_dates = {cmkt: set(grp["observation_date"]) for cmkt, grp in ml_w.groupby("canonical_market")}
    canon_dist_ml = ml_w.groupby("canonical_market")["district"].first().to_dict()

    # Build strict 1:1 market_id -> canonical_market map from Wheat reference
    raw_wheat_files = sorted(glob.glob(str(CACHE_DIR / "raw_wheat_*.parquet")))
    mkt_id_to_canon = {}
    if raw_wheat_files:
        w = pd.concat([pd.read_parquet(f) for f in raw_wheat_files], ignore_index=True)
        w["dt"] = w["date"].str[:10]
        mkt_dates = {int(mid): set(grp["dt"]) for mid, grp in w.groupby("market_id")}
        mkt_to_did = w.groupby("market_id")["census_district_id"].first().to_dict()

        did_votes = {}
        for mid, s1 in mkt_dates.items():
            if len(s1) < 5:
                continue
            best_j, second_j, best_cm = 0.0, 0.0, None
            for cmkt, s2 in canon_dates.items():
                ovlp = len(s1 & s2)
                if ovlp == 0:
                    continue
                j = ovlp / len(s1 | s2)
                if j > best_j:
                    second_j, best_j, best_cm = best_j, j, cmkt
                elif j > second_j:
                    second_j = j
            if best_j >= 0.70 and (best_j - second_j) >= 0.15:
                did_votes.setdefault(int(mkt_to_did[mid]), []).append(canon_dist_ml[best_cm])

        did_to_dist = {did: votes[0] for did, votes in did_votes.items() if len(set(votes)) == 1}
        within_matched = {}
        for mid, s1 in mkt_dates.items():
            if len(s1) < 5:
                continue
            dname = did_to_dist.get(int(mkt_to_did[mid]))
            if not dname:
                continue
            dist_cmkts = [cm for cm, dn in canon_dist_ml.items() if dn == dname]
            best_j, second_j, best_cm = 0.0, 0.0, None
            for cmkt in dist_cmkts:
                s2 = canon_dates[cmkt]
                ovlp = len(s1 & s2)
                if ovlp == 0:
                    continue
                j = ovlp / len(s1 | s2)
                if j > best_j:
                    second_j, best_j, best_cm = best_j, j, cmkt
                elif j > second_j:
                    second_j = j
            if best_j >= 0.70 and (best_j - second_j) >= 0.10:
                within_matched[mid] = (best_cm, best_j)

        by_cm = {}
        for mid, (cm, bj) in within_matched.items():
            if cm not in by_cm or bj > by_cm[cm][1]:
                by_cm[cm] = (mid, bj)
        mkt_id_to_canon = {v[0]: k for k, v in by_cm.items()}

    all_frames = []
    for crop in PRIORITY_CROPS:
        safe = crop.lower().replace("/", "_").replace("(", "_").replace(")", "_").replace(" ", "_")
        # Support legacy raw_wheat_*.parquet naming as well as raw_{safe}_*.parquet
        pattern = str(CACHE_DIR / ("raw_wheat_*.parquet" if crop == "Wheat" else f"raw_{safe}_*.parquet"))
        files = sorted(glob.glob(pattern))
        if not files:
            continue
        cdf = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
        if len(cdf) == 0:
            continue
        cdf["dt"] = cdf["date"].str[:10]
        recs = []
        for r in cdf.itertuples():
            cmkt = mkt_id_to_canon.get(int(r.market_id))
            if not cmkt or pd.isna(r.quantity):
                continue
            recs.append({
                "observation_date": r.dt,
                "state": "Uttar Pradesh",
                "district": canon_to_district.get(cmkt, canon_dist_ml.get(cmkt, "")),
                "canonical_market": cmkt,
                "commodity": crop,
                "variety": np.nan,
                "arrival_quantity_tonnes": float(r.quantity),
                "raw_arrival_value": float(r.quantity),
                "raw_arrival_unit": "Tonnes",
                "source_name": "ceda_agmarknet_arrival",
                "published_at": f"{r.dt}T18:00:00+05:30",
            })
        if recs:
            all_frames.append(pd.DataFrame(recs))

    if all_frames:
        final_df = pd.concat(all_frames, ignore_index=True)
        final_df = final_df.drop_duplicates(subset=["observation_date", "canonical_market", "commodity"]).copy()
        final_df = final_df.sort_values(["observation_date", "canonical_market", "commodity"]).reset_index(drop=True)
        final_df["variety"] = final_df["variety"].astype("object")
        final_df["arrival_quantity_tonnes"] = final_df["arrival_quantity_tonnes"].astype("float64")
        final_df["raw_arrival_value"] = final_df["raw_arrival_value"].astype("float64")
        final_df.to_parquet(OUT_PARQUET, index=False)
        print(f"\n=== REBUILT {OUT_PARQUET} ===")
        print(f"Total canonical rows: {len(final_df):,} | Markets: {final_df['canonical_market'].nunique()} | Date range: {final_df['observation_date'].min()} to {final_df['observation_date'].max()}")
        print(f"By crop: {final_df['commodity'].value_counts().to_dict()}")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-calls", type=int, default=37, help="Max API calls in this run")
    args = parser.parse_args()

    api_key = load_ceda_key()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "KisanOS/1.0",
    }
    remaining = [99]
    calls_used = [0]

    def call_api(method: str, endpoint: str, payload: dict = None, timeout: int = 60):
        if calls_used[0] >= args.max_calls or remaining[0] <= 1:
            raise RuntimeError("QUOTA_STOP")
        url = f"https://api.ceda.ashoka.edu.in/v1{endpoint}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            calls_used[0] += 1
            rem = r.headers.get("RateLimit-Remaining")
            if rem is not None:
                remaining[0] = int(rem)
            return json.loads(r.read().decode())["output"]

    # Cache geographies & commodities locally so we don't spend 2 calls every run
    geo_cache = CACHE_DIR / "geographies.json"
    comm_cache = CACHE_DIR / "commodities.json"

    if geo_cache.exists():
        geo_data = json.loads(geo_cache.read_text())
    else:
        geo_data = call_api("GET", "/agmarknet/geographies")["data"]
        geo_cache.write_text(json.dumps(geo_data))

    if comm_cache.exists():
        comm_data = json.loads(comm_cache.read_text())
    else:
        comm_data = call_api("GET", "/agmarknet/commodities")["data"]
        comm_cache.write_text(json.dumps(comm_data))

    up_dist_ids = [g["census_district_id"] for g in geo_data if g["census_state_id"] == 9]
    comm_name_to_id = {c["commodity_name"].strip(): c["commodity_id"] for c in comm_data}

    # Build task queue: 2024-2025 across all priority crops first, then 2021-2023
    tasks = []
    for yr_group in [[2024, 2025], [2023, 2022, 2021]]:
        for crop in PRIORITY_CROPS:
            cid = comm_name_to_id.get(crop)
            if cid is None:
                continue
            safe = crop.lower().replace("/", "_").replace("(", "_").replace(")", "_").replace(" ", "_")
            for yr in yr_group:
                max_m = 10 if yr == 2025 else 12
                for mo in range(1, max_m + 1):
                    fname = CACHE_DIR / (f"raw_wheat_{yr}_{mo:02d}.parquet" if crop == "Wheat" else f"raw_{safe}_{yr}_{mo:02d}.parquet")
                    if not fname.exists():
                        last_d = calendar.monthrange(yr, mo)[1]
                        tasks.append((crop, cid, fname, f"{yr:04d}-{mo:02d}-01", f"{yr:04d}-{mo:02d}-{last_d:02d}"))

    print(f"Pending (crop, month) chunks remaining: {len(tasks):,}. Running up to {args.max_calls} calls this batch...")

    for crop, cid, fname, fd, td in tasks:
        if calls_used[0] >= args.max_calls or remaining[0] <= 1:
            print(f"Stopping cleanly: calls_used={calls_used[0]}, remaining_quota={remaining[0]}.")
            break
        try:
            out = call_api(
                "POST",
                "/agmarknet/quantities",
                {"commodity_id": cid, "state_id": 9, "district_id": up_dist_ids, "from_date": fd, "to_date": td},
                timeout=60,
            )
            rows = out.get("data", [])
            pd.DataFrame(rows).to_parquet(fname, index=False)
            print(f"  [{calls_used[0]}/{args.max_calls}] {crop} {fd}..{td}: {len(rows):,} rows (quota left: {remaining[0]})")
            time.sleep(0.4)
        except urllib.error.HTTPError as e:
            print(f"  Stopped on HTTP {e.code} ({fd}..{td})")
            break
        except Exception as e:
            print(f"  Skipped {crop} {fd}..{td}: {e}")
            continue

    rebuild_parquet()

if __name__ == "__main__":
    main()
