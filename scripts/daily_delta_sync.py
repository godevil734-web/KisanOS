#!/usr/bin/env python3
"""
scripts/daily_delta_sync.py
Automated Daily Delta Sync for Kisan OS (UP Mandis Only).

1. Fetches latest UP current-month Weekly & Monthly Agmarknet 2.0 arrivals (source_priority=1)
   and updates data/arrivals_raw/primary/ + artifacts/up_mandi_arrivals_primary.parquet.
2. Fetches latest UP daily prices from data.gov.in (limit=500, sorted descending by arrival_date).
3. Leaves CEDA PID 10121 (up_mandi_arrivals_ceda.parquet) and governance files untouched.
"""

import json
import os
import subprocess
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

from scripts.fetch_agmarknet_primary import (
    JSON_MONTHLY_DIR,
    JSON_WEEKLY_DIR,
    PRIMARY_DIR,
    fetch_json_with_retry,
    fetch_weekly_month,
    parse_arrivals_table,
    sanitize_crop_name,
)

ENV_PATH = ROOT_DIR / "backend" / ".env"
QUEUE_PATH = ROOT_DIR / "artifacts" / "queued_up_commodities.json"
PRIMARY_PARQUET = ROOT_DIR / "artifacts" / "up_mandi_arrivals_primary.parquet"
DAILY_PRICES_PARQUET = ROOT_DIR / "artifacts" / "up_daily_prices_latest.parquet"


def load_env_key(name: str) -> str:
    if not ENV_PATH.exists():
        return ""
    for line in ENV_PATH.read_text().splitlines():
        s = line.strip()
        if s.startswith(f"{name}="):
            return s.split("=", 1)[1].strip().strip("\"'")
    return ""


def sync_latest_data_gov_prices():
    api_key = load_env_key("DATA_GOV_API_KEY") or load_env_key("DATA_GOV_IN_API_KEY")
    rid = load_env_key("DATA_GOV_RESOURCE_ID") or "9ef84268-d588-465a-a308-a864a43d0070"
    if not api_key:
        print("[DeltaSync] No DATA_GOV_API_KEY found; skipping data.gov.in daily price sync.")
        return 0
    url = (
        f"https://api.data.gov.in/resource/{rid}"
        f"?api-key={api_key}&format=json&limit=500&filters[state]=Uttar%20Pradesh"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "KisanOS-DeltaSync/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    records = data.get("records", [])
    if not records:
        print("[DeltaSync] data.gov.in returned 0 UP records.")
        return 0
    df = pd.DataFrame(records)
    df["parsed_date"] = pd.to_datetime(df["arrival_date"], dayfirst=True, errors="coerce")
    df = df.sort_values("parsed_date", ascending=False).drop(columns=["parsed_date"])
    df.to_parquet(DAILY_PRICES_PARQUET, index=False)
    print(f"[DeltaSync] Saved {len(df)} latest UP daily price records -> {DAILY_PRICES_PARQUET} (max date: {df['arrival_date'].iloc[0]})")
    return len(df)


def sync_current_month_agmarknet():
    now = datetime.now()
    yr, mo = now.year, now.month
    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    up_crops = [c for c in queue if c["ml_rows"] > 0]

    new_monthly, new_weekly = [], []
    print(f"[DeltaSync] Refreshing {len(up_crops)} UP commodities for {yr}-{mo:02d}...")
    for item in up_crops:
        cname = item["commodity_name"]
        sc = sanitize_crop_name(cname)
        cid = item["agmarknet_id"]

        # Refresh current month monthly
        m_url = (
            f"https://api.agmarknet.gov.in/v1/price-trend/wholesale-arrivals-monthly"
            f"?report_mode=MarketwiseAll&commodity={cid}&year={yr}&month={mo}&state=34&district=0&export=false"
        )
        m_data = fetch_json_with_retry(m_url)
        if isinstance(m_data, dict) and "rows" in m_data:
            (JSON_MONTHLY_DIR / f"agmarknet_monthly_{sc}_{yr}_{mo:02d}.json").write_text(
                json.dumps(m_data, indent=2), encoding="utf-8"
            )
            new_monthly.extend(parse_arrivals_table(m_data, cname, f"{yr}-{mo:02d}-01"))

        # Refresh current month weekly (paired wk2 + wk4)
        for wk_call, prev_wk in ((2, 1), (4, 3)):
            w_url = (
                f"https://api.agmarknet.gov.in/v1/price-trend/wholesale-arrivals-weekly"
                f"?report_mode=MarketwiseAll&commodity={cid}&year={yr}&month={mo}&week={wk_call}&state=34&export=false"
            )
            w_data = fetch_json_with_retry(w_url)
            if isinstance(w_data, dict) and "rows" in w_data:
                (JSON_WEEKLY_DIR / f"agmarknet_weekly_{sc}_{yr}_{mo:02d}_wk{wk_call}.json").write_text(
                    json.dumps(w_data, indent=2), encoding="utf-8"
                )
                w_recs, _ = fetch_weekly_month(cname, sc, cid, yr, mo)
                new_weekly.extend(w_recs)

    # Merge into master CSVs & rebuild unified + primary-only parquets
    if new_monthly:
        m_csv = PRIMARY_DIR / "agmarknet_monthly_all_crops_2021_2026.csv"
        old_m = pd.read_csv(m_csv) if m_csv.exists() else pd.DataFrame()
        pd.concat([old_m, pd.DataFrame(new_monthly)], ignore_index=True).drop_duplicates(
            subset=["observation_date", "canonical_market", "commodity"], keep="last"
        ).to_csv(m_csv, index=False)

    if new_weekly:
        w_csv = PRIMARY_DIR / "agmarknet_weekly_all_crops_2021_2026.csv"
        old_w = pd.read_csv(w_csv) if w_csv.exists() else pd.DataFrame()
        pd.concat([old_w, pd.DataFrame(new_weekly)], ignore_index=True).drop_duplicates(
            subset=["observation_date", "canonical_market", "commodity"], keep="last"
        ).to_csv(w_csv, index=False)

    subprocess.run([sys.executable, str(ROOT_DIR / "scripts" / "build_up_arrivals.py")], check=True)
    full = pd.read_parquet(ROOT_DIR / "artifacts" / "up_mandi_arrivals.parquet")
    full[full["source_name"] == "agmarknet_dmi_primary"].to_parquet(PRIMARY_PARQUET, index=False)
    print(f"[DeltaSync] Updated {PRIMARY_PARQUET} cleanly.")


if __name__ == "__main__":
    sync_latest_data_gov_prices()
    if "--full-agmarknet" in sys.argv:
        sync_current_month_agmarknet()
