#!/usr/bin/env python3
"""
Fetch strictly historical observed daily weather (ERA5 / ERA5-Land via Open-Meteo Archive)
for all 74 Uttar Pradesh districts in kisan_os_ml_ready.parquet (2021-01-01 to 2026-11-09).
Preserves NaN where unavailable; zero synthetic imputation.
"""

import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

OUT_PATH = Path("artifacts/up_districts_weather_2021_2026.parquet")
OUT_PATH.parent.mkdir(parents=True, exist_ok=True)

QUERY_OVERRIDES = {
    "Ambedkarnagar": "Akbarpur, Ambedkar Nagar, Uttar Pradesh",
    "Badaun": "Budaun, Uttar Pradesh",
    "Bhadohi(Sant Ravi Nagar)": "Bhadohi, Uttar Pradesh",
    "Bulandshahar": "Bulandshahr, Uttar Pradesh",
    "Chitrakut": "Chitrakoot, Uttar Pradesh",
    "Farukhabad": "Farrukhabad, Uttar Pradesh",
    "Gautam Budh Nagar": "Greater Noida, Uttar Pradesh",
    "Jalaun (Orai)": "Orai, Uttar Pradesh",
    "Kannuj": "Kannauj, Uttar Pradesh",
    "Kanpur Dehat": "Akbarpur, Kanpur Dehat, Uttar Pradesh",
    "Khiri (Lakhimpur)": "Lakhimpur, Uttar Pradesh",
    "Lakhimpur": "Lakhimpur, Uttar Pradesh",
    "Mau(Maunathbhanjan)": "Mau, Uttar Pradesh",
    "Pillibhit": "Pilibhit, Uttar Pradesh",
    "Raebarelli": "Raebareli, Uttar Pradesh",
    "Siddharth Nagar": "Naugarh, Siddharthnagar, Uttar Pradesh",
    "Sonbhadra": "Robertsganj, Sonbhadra, Uttar Pradesh",
}

def geocode_district(dist_name: str):
    q = QUERY_OVERRIDES.get(dist_name, f"{dist_name}, Uttar Pradesh, India")
    city = q.split(",")[0].strip()
    url = f"https://geocoding-api.open-meteo.com/v1/search?name={urllib.parse.quote(city)}&count=10&language=en&format=json"
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=20) as resp:
                data = json.loads(resp.read().decode())
            results = data.get("results", [])
            for r in results:
                if r.get("country_code") == "IN" and "Uttar Pradesh" in str(r.get("admin1", "")):
                    return float(r["latitude"]), float(r["longitude"]), r.get("name")
            for r in results:
                if r.get("country_code") == "IN":
                    return float(r["latitude"]), float(r["longitude"]), r.get("name")
            if results:
                return float(results[0]["latitude"]), float(results[0]["longitude"]), results[0].get("name")
            return None, None, None
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return None, None, None

df_dists = pd.read_parquet("kisan_os_ml_ready.parquet", columns=["district"])
districts = sorted(df_dists["district"].unique())
print(f"Resolving coordinates for {len(districts)} UP districts...")

coords = []
failed = []
for i, dist in enumerate(districts, 1):
    lat, lon, resolved_name = geocode_district(dist)
    if lat is None:
        print(f"  [{i}/{len(districts)}] {dist}: GEOCODE FAILED")
        failed.append(dist)
    else:
        coords.append((dist, lat, lon, resolved_name))
    time.sleep(0.08)

print(f"Resolved {len(coords)}/{len(districts)} districts. Fetching ERA5 Archive in batches of 15...")

all_rows = []
batch_size = 15
for b_start in range(0, len(coords), batch_size):
    batch = coords[b_start : b_start + batch_size]
    lats = ",".join(f"{c[1]:.4f}" for c in batch)
    lons = ",".join(f"{c[2]:.4f}" for c in batch)
    url = (
        f"https://archive-api.open-meteo.com/v1/archive?"
        f"latitude={lats}&longitude={lons}"
        f"&start_date=2021-01-01&end_date=2026-11-09"
        f"&daily=temperature_2m_max,temperature_2m_min,precipitation_sum,et0_fao_evapotranspiration,soil_moisture_0_to_7cm_mean"
        f"&timezone=Asia/Kolkata"
    )
    ok = False
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=45) as resp:
                payload = json.loads(resp.read().decode())
            items = payload if isinstance(payload, list) else [payload]
            for (dist, lat, lon, _), wdata in zip(batch, items):
                daily = wdata.get("daily", {})
                times = daily.get("time", [])
                tmax = daily.get("temperature_2m_max", [])
                tmin = daily.get("temperature_2m_min", [])
                prcp = daily.get("precipitation_sum", [])
                et0 = daily.get("et0_fao_evapotranspiration", [])
                sm = daily.get("soil_moisture_0_to_7cm_mean", [])
                for idx, dt in enumerate(times):
                    all_rows.append({
                        "district": dist,
                        "weather_date": dt,
                        "latitude": lat,
                        "longitude": lon,
                        "temp_max": tmax[idx] if idx < len(tmax) else None,
                        "temp_min": tmin[idx] if idx < len(tmin) else None,
                        "precipitation_sum": prcp[idx] if idx < len(prcp) else None,
                        "et0": et0[idx] if idx < len(et0) else None,
                        "soil_moisture": sm[idx] if idx < len(sm) else None,
                    })
            ok = True
            print(f"  Fetched batch {b_start // batch_size + 1}/{(len(coords) + batch_size - 1) // batch_size} ({len(batch)} districts)")
            break
        except Exception as e:
            print(f"  Batch {b_start // batch_size + 1} retry {attempt + 1}: {e}")
            time.sleep(2.0 * (attempt + 1))
    if not ok:
        failed.extend([c[0] for c in batch])
    time.sleep(0.5)

wdf = pd.DataFrame(all_rows)
wdf.to_parquet(OUT_PATH, index=False)
print(f"\nSaved {len(wdf):,} weather rows across {wdf['district'].nunique()}/{len(districts)} districts to {OUT_PATH}.")
if failed:
    print(f"Failed districts ({len(failed)}): {failed}")
for col in ["temp_max", "temp_min", "precipitation_sum", "et0", "soil_moisture"]:
    nc = wdf[col].isna().sum()
    print(f"  {col}: {nc:,} NaNs ({nc/len(wdf)*100:.2f}%)")
