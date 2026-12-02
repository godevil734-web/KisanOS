#!/usr/bin/env python3
"""
Enrich Open-Meteo ERA5-Land Cache with Agro-Climatic Variables:
- soil_moisture_7_to_28cm_mean
- shortwave_radiation_sum
- vapour_pressure_deficit_max
Merges cleanly with artifacts/up_districts_weather_2021_2026.parquet for all 74 UP districts.
Preserves NaN where unavailable; zero synthetic fill.
"""

import json
import time
import urllib.request
from pathlib import Path

import pandas as pd

BASE_WEATHER_PATH = Path("artifacts/up_districts_weather_2021_2026.parquet")
OUT_AGRO_PATH = Path("artifacts/up_districts_agro_weather_2021_2026.parquet")

base_df = pd.read_parquet(BASE_WEATHER_PATH).drop_duplicates(subset=["district", "weather_date"]).copy()
dist_coords = (
    base_df[["district", "latitude", "longitude"]]
    .drop_duplicates(subset=["district"])
    .sort_values("district")
    .reset_index(drop=True)
)
print(f"Loaded {len(base_df):,} base weather rows across {len(dist_coords)} districts.")

# Resume support if partial exists
agro_rows = []
batch_size = 15
total_batches = (len(dist_coords) + batch_size - 1) // batch_size

for b_idx, b_start in enumerate(range(0, len(dist_coords), batch_size), 1):
    batch = dist_coords.iloc[b_start : b_start + batch_size]
    lats = ",".join(f"{r.latitude:.4f}" for r in batch.itertuples())
    lons = ",".join(f"{r.longitude:.4f}" for r in batch.itertuples())

    url = (
        f"https://archive-api.open-meteo.com/v1/archive?"
        f"latitude={lats}&longitude={lons}"
        f"&start_date=2021-01-01&end_date=2026-11-09"
        f"&daily=soil_moisture_7_to_28cm_mean,shortwave_radiation_sum,vapour_pressure_deficit_max"
        f"&timezone=Asia/Kolkata"
    )
    ok = False
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=45) as resp:
                payload = json.loads(resp.read().decode())
            items = payload if isinstance(payload, list) else [payload]
            for row_meta, wdata in zip(batch.itertuples(), items):
                daily = wdata.get("daily", {})
                times = daily.get("time", [])
                sm_root = daily.get("soil_moisture_7_to_28cm_mean", [])
                rad = daily.get("shortwave_radiation_sum", [])
                vpd = daily.get("vapour_pressure_deficit_max", [])
                for idx, dt in enumerate(times):
                    agro_rows.append({
                        "district": row_meta.district,
                        "weather_date": dt,
                        "soil_moisture_7_to_28cm": sm_root[idx] if idx < len(sm_root) else None,
                        "shortwave_radiation_sum": rad[idx] if idx < len(rad) else None,
                        "vpd_max": vpd[idx] if idx < len(vpd) else None,
                    })
            ok = True
            print(f"  Fetched agro batch {b_idx}/{total_batches} ({len(batch)} districts)")
            break
        except Exception as e:
            wait_s = 12 * (attempt + 1)
            print(f"  Batch {b_idx} retry {attempt + 1} ({e}); sleeping {wait_s}s...")
            time.sleep(wait_s)
    if not ok:
        print(f"  WARNING: Batch {b_idx} failed after retries.")
    if b_idx < total_batches:
        time.sleep(10)

agro_df = pd.DataFrame(agro_rows).drop_duplicates(subset=["district", "weather_date"])
merged = base_df.merge(agro_df, on=["district", "weather_date"], how="left")
merged.to_parquet(OUT_AGRO_PATH, index=False)

print(f"\nSaved {len(merged):,} enriched agro-weather rows across {merged['district'].nunique()} districts to {OUT_AGRO_PATH}.")
print("Columns:", list(merged.columns))
for col in ["soil_moisture", "soil_moisture_7_to_28cm", "shortwave_radiation_sum", "vpd_max", "et0", "precipitation_sum"]:
    nc = merged[col].isna().sum()
    print(f"  {col:<26}: {nc:,} NaNs ({nc/len(merged)*100:.2f}%)")
