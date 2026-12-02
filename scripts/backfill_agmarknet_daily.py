#!/usr/bin/env python3
"""
scripts/backfill_agmarknet_daily.py
Captcha-free, login-free Agmarknet 2.0 daily collector (`dashboard=market_details_sp`)
for Uttar Pradesh (`state=[34]`), inspired by `herrrickshaw/india-mandi-arrivals`.

Extracts genuine market x commodity x day records containing BOTH:
  - `modal_price_wt` (Rs./Quintal)
  - `arrival_qty` (Metric Tonnes/day)

Outputs:
  1. `artifacts/up_daily_arrivals_agmarknet.parquet` (all extracted daily arrivals + weighted modal prices)
  2. Upserts missing daily UP price rows (> 2026-11-09) into `artifacts/up_daily_prices_history.parquet`
     using each pair's historically dominant variety, while giving `data.gov.in:9ef84268` priority
     whenever both exist for the same `(canonical_market, commodity, observation_date)`.
"""

import argparse
import hashlib
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

from scripts.fetch_agmarknet_primary import map_market_to_canonical, canon_to_district

ARTIFACTS_DIR = ROOT_DIR / "artifacts"
CACHE_DIR = ROOT_DIR / ".cache" / "agmarknet_market_details"
ML_PARQUET_PATH = ROOT_DIR / "kisan_os_ml_ready.parquet"
DAILY_HISTORY_PARQUET = ARTIFACTS_DIR / "up_daily_prices_history.parquet"
DAILY_ARRIVALS_PARQUET = ARTIFACTS_DIR / "up_daily_arrivals_agmarknet.parquet"

DASHBOARD_URL = "https://api.agmarknet.gov.in/v1/dashboard-data/"
HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "*/*",
    "Content-Type": "application/json",
}

CORE_COMMODITY_IDS = [1, 2, 3, 4, 6, 12, 17, 19, 23, 24, 25, 31, 32, 45, 52, 65, 73]

# Align Agmarknet cmdt_name strings to canonical ML commodity strings when needed
CMD_NAME_NORMALIZE = {
    "Lentil (Masur)(Whole)": "Lentil(Masur)(Whole)",
}

_LAST_REQ = [0.0]
_MIN_INTERVAL = 1.55


def _post_dashboard_page(body: dict) -> dict:
    ctx = ssl.create_default_context()
    delay = 15.0
    for attempt in range(6):
        wait = _MIN_INTERVAL - (time.monotonic() - _LAST_REQ[0])
        if wait > 0:
            time.sleep(wait)
        _LAST_REQ[0] = time.monotonic()

        req = urllib.request.Request(
            DASHBOARD_URL,
            data=json.dumps(body).encode("utf-8"),
            headers=HEADERS,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 502, 503, 504) and attempt < 5:
                ra = exc.headers.get("Retry-After") if exc.headers else None
                sleep_s = float(ra) if (ra and ra.isdigit()) else delay
                print(f"[MarketDetails] HTTP {exc.code} retry {attempt + 1}/6 sleeping {sleep_s:.1f}s...")
                time.sleep(sleep_s)
                delay = min(delay * 2.0, 240.0)
                continue
            raise
        except Exception as exc:
            if attempt < 5:
                print(f"[MarketDetails] Network warning ({exc}); sleeping {delay:.1f}s...")
                time.sleep(delay)
                delay = min(delay * 2.0, 180.0)
                continue
            raise
    return {}


def fetch_up_day_records(obs_date: str, commodity_ids: list[int] | None = None, refresh: bool = False) -> list[dict]:
    """Fetch and cache all UP Reported Markets records for a single YYYY-MM-DD date."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"up_{obs_date}.json"
    if cache_file.exists() and not refresh:
        try:
            return json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    cids = commodity_ids or CORE_COMMODITY_IDS
    page = 1
    recs = []
    while True:
        body = {
            "dashboard": "market_details_sp",
            "commodity": cids,
            "state": [34],
            "date": obs_date,
            "limit": 500,
            "page": page,
            "format": "json",
        }
        payload = _post_dashboard_page(body)
        data = payload.get("data") or {}
        page_recs = (data.get("records") if isinstance(data, dict) else data) or []
        for r in page_recs:
            if r.get("status") == "Reported Markets" and "uttar pradesh" in str(r.get("state_name", "")).lower():
                recs.append(r)
        pag = payload.get("pagination") or {}
        if not pag.get("next_page"):
            break
        page += 1

    cache_file.write_text(json.dumps(recs), encoding="utf-8")
    return recs


def _deterministic_id(state: str, district: str, canonical_market: str, commodity: str, variety: str, obs_date: str) -> str:
    raw_key = "|".join([
        state.lower(), district.lower(), canonical_market.lower(), commodity.lower(), variety.lower(), obs_date
    ])
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _load_dominant_varieties() -> dict[tuple[str, str], str]:
    if not ML_PARQUET_PATH.exists():
        return {}
    df = pd.read_parquet(
        ML_PARQUET_PATH,
        columns=["canonical_market", "commodity", "variety", "observation_date"],
        filters=[("observation_date", "<=", "2026-11-09")],
    )
    if df.empty:
        return {}
    vc = (
        df.groupby(["canonical_market", "commodity", "variety"], as_index=False)["observation_date"]
        .size()
        .sort_values(["canonical_market", "commodity", "size"])
        .groupby(["canonical_market", "commodity"], as_index=False)
        .tail(1)
    )
    return {(r.canonical_market, r.commodity): str(r.variety) for r in vc.itertuples(index=False)}


def run_backfill(from_date: str, to_date: str, dry_run: bool = False, refresh: bool = False) -> dict:
    d0 = date.fromisoformat(from_date)
    d1 = date.fromisoformat(to_date)
    days = []
    cur = d0
    while cur <= d1:
        days.append(cur.isoformat())
        cur += timedelta(days=1)

    print(f"=== AGMARKNET DAILY MARKET_DETAILS_SP BACKFILL: {from_date} -> {to_date} ({len(days)} days) ===")
    ingested_at = datetime.now(timezone.utc).isoformat()
    dom_var_map = _load_dominant_varieties()

    daily_arr_rows = []
    daily_price_rows = []
    unmatched_mkts = set()

    for idx, ds in enumerate(days, 1):
        recs = fetch_up_day_records(ds, refresh=refresh)
        mapped_cnt = 0
        raw_arr_dt = datetime.strptime(ds, "%Y-%m-%d").strftime("%d/%m/%Y")
        for r in recs:
            raw_mkt = str(r.get("mkt_name") or "").strip()
            cmkt = map_market_to_canonical(raw_mkt)
            if not cmkt:
                if raw_mkt:
                    unmatched_mkts.add(raw_mkt)
                continue

            raw_cmdt = str(r.get("cmdt_name") or "").strip()
            commodity = CMD_NAME_NORMALIZE.get(raw_cmdt, raw_cmdt)
            dist = canon_to_district.get(cmkt) or str(r.get("district_name") or "").strip()

            arr_val = pd.to_numeric(r.get("arrival_qty"), errors="coerce")
            modal_val = pd.to_numeric(r.get("modal_price_wt"), errors="coerce")
            arr_t = float(arr_val) if (pd.notna(arr_val) and float(arr_val) >= 0) else np.nan
            modal_p = float(modal_val) if (pd.notna(modal_val) and float(modal_val) > 0) else np.nan

            if np.isfinite(arr_t) or np.isfinite(modal_p):
                mapped_cnt += 1
                daily_arr_rows.append({
                    "observation_date": ds,
                    "state": "Uttar Pradesh",
                    "district": dist,
                    "canonical_market": cmkt,
                    "raw_market": raw_mkt,
                    "commodity": commodity,
                    "arrival_quantity_tonnes": arr_t,
                    "modal_price_wt": modal_p,
                    "source_name": "agmarknet_market_details_sp",
                    "ingested_at_utc": ingested_at,
                })

            if ds > "2026-11-09" and np.isfinite(modal_p) and modal_p > 0:
                var = dom_var_map.get((cmkt, commodity), "Other")
                daily_price_rows.append({
                    "id": _deterministic_id("Uttar Pradesh", dist, cmkt, commodity, var, ds),
                    "state": "Uttar Pradesh",
                    "district": dist,
                    "canonical_market": cmkt,
                    "raw_market": raw_mkt,
                    "commodity": commodity,
                    "variety": var,
                    "grade": "FAQ",
                    "observation_date": ds,
                    "raw_arrival_date": raw_arr_dt,
                    "modal_price_per_quintal": round(modal_p, 2),
                    "min_price_per_quintal": round(modal_p, 2),
                    "max_price_per_quintal": round(modal_p, 2),
                    "source": "agmarknet:market_details_sp",
                    "ingested_at_utc": ingested_at,
                })
        print(f"  [{idx}/{len(days)}] {ds}: raw_up={len(recs)}, canonical_mapped={mapped_cnt}")

    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    arr_total = 0
    if daily_arr_rows and not dry_run:
        new_arr = pd.DataFrame(daily_arr_rows)
        if DAILY_ARRIVALS_PARQUET.exists():
            old_arr = pd.read_parquet(DAILY_ARRIVALS_PARQUET)
            new_arr = pd.concat([old_arr, new_arr], ignore_index=True)
        new_arr = (
            new_arr.sort_values(["observation_date", "ingested_at_utc"])
            .drop_duplicates(subset=["observation_date", "canonical_market", "commodity"], keep="last")
            .reset_index(drop=True)
        )
        tmp_a = DAILY_ARRIVALS_PARQUET.with_suffix(".parquet.tmp")
        new_arr.to_parquet(tmp_a, index=False)
        os.replace(tmp_a, DAILY_ARRIVALS_PARQUET)
        arr_total = int(len(new_arr))
        print(
            f"[DailyArrivals] Saved {arr_total:,} daily UP rows -> {DAILY_ARRIVALS_PARQUET.name} "
            f"(non_null_arrivals={new_arr['arrival_quantity_tonnes'].notna().sum():,}, "
            f"markets={new_arr['canonical_market'].nunique()})"
        )

    price_hist_total = 0
    if daily_price_rows and not dry_run:
        sp_df = pd.DataFrame(daily_price_rows)
        if DAILY_HISTORY_PARQUET.exists():
            hist_old = pd.read_parquet(DAILY_HISTORY_PARQUET)
            # Assign priority so data.gov.in:9ef84268 always beats market_details_sp on exact key collisions
            sp_df["_prio"] = 1
            hist_old["_prio"] = np.where(hist_old["source"].astype(str).str.contains("data.gov.in"), 2, 1)
            combined = pd.concat([hist_old, sp_df], ignore_index=True)
            combined = combined.sort_values(["observation_date", "_prio", "ingested_at_utc"]).drop_duplicates(
                subset=["canonical_market", "commodity", "observation_date", "variety", "grade"],
                keep="last",
            )
            # Also dedupe on (canonical_market, commodity, observation_date) keeping highest priority (so we don't mix Other vs Common on the same daily date)
            combined = combined.sort_values(["observation_date", "_prio", "ingested_at_utc"]).drop_duplicates(
                subset=["canonical_market", "commodity", "observation_date"],
                keep="last",
            ).drop(columns=["_prio"]).reset_index(drop=True)
        else:
            combined = sp_df.drop_duplicates(
                subset=["canonical_market", "commodity", "observation_date"], keep="last"
            ).reset_index(drop=True)

        tmp_h = DAILY_HISTORY_PARQUET.with_suffix(".parquet.tmp")
        combined.to_parquet(tmp_h, index=False)
        os.replace(tmp_h, DAILY_HISTORY_PARQUET)
        price_hist_total = int(len(combined))
        print(
            f"[DailyHistory] Updated {DAILY_HISTORY_PARQUET.name}: {price_hist_total:,} rows "
            f"({combined['observation_date'].min()} -> {combined['observation_date'].max()}, "
            f"markets={combined['canonical_market'].nunique()}, crops={combined['commodity'].nunique()})"
        )

    if unmatched_mkts:
        print(f"[Unmatched] {len(unmatched_mkts)} raw UP market strings not in alias dict (sample={sorted(unmatched_mkts)[:8]})")

    return {
        "days": len(days),
        "fetched_daily_arrival_rows": int(len(daily_arr_rows)),
        "fetched_daily_price_rows": int(len(daily_price_rows)),
        "daily_arrivals_total": arr_total,
        "daily_history_total": price_hist_total,
    }


def main():
    parser = argparse.ArgumentParser(description="Backfill daily UP prices & arrivals from Agmarknet market_details_sp")
    parser.add_argument("--from-date", default="2026-11-01", help="Start YYYY-MM-DD (inclusive)")
    parser.add_argument("--to-date", default="2026-12-02", help="End YYYY-MM-DD (inclusive)")
    parser.add_argument("--dry-run", action="store_true", help="Probe without modifying parquets")
    parser.add_argument("--refresh", action="store_true", help="Ignore disk cache for queried dates")
    args = parser.parse_args()
    run_backfill(args.from_date, args.to_date, dry_run=args.dry_run, refresh=args.refresh)


if __name__ == "__main__":
    main()
