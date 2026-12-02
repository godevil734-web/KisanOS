#!/usr/bin/env python3
"""
scripts/enrich_ml_upag_features.py
Non-destructive domain-engineered UPAG + debiased Agmarknet feature join for Kisan OS.

Adds to kisan_os_ml_ready.parquet (preserving all existing rows, columns, and strict NaNs):
  1. official_msp                   - CACP MSP (Rs/Qtl) for (upag_msp_crop, crop_year)
  2. price_to_msp_ratio             - modal_price_per_quintal / official_msp
  3. district_prev_year_production  - Previous crop year UPAG UP district production (tonnes)
  4. district_prev_year_yield       - Previous crop year UPAG UP district yield (kg/ha)
  5. is_harvest_month               - 1.0/0.0 from UP crop calendar (#9AC23C), NaN if unmapped
  6. is_sowing_month                - 1.0/0.0 from UP crop calendar (#3187B9), NaN if unmapped
  7. normalized_arrival_per_market  - Total arrivals * paddy_factor / active reporting markets
                                      (strictly backward-looking D-1 as-of join, 7-day tolerance)

Strict Constraints:
  - Never modifies raw artifacts/up_mandi_arrivals.parquet or artifacts/up_mandi_arrivals_ceda.parquet
  - Never modifies step2_3_proposed_213_aliases.csv or human_verification_workbook.csv
  - Preserves strict NaN for unreported arrivals/UPAG values (never zero-fill missing data)
"""

import argparse
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

ROOT_DIR = Path(__file__).resolve().parents[1]
ML_PARQUET_PATH = ROOT_DIR / "kisan_os_ml_ready.parquet"
UPAG_DIR = ROOT_DIR / "data" / "external_upag" / "upag"
CROSSWALK_DIR = ROOT_DIR / "data" / "external_upag" / "crosswalks"
PRIMARY_ARRIVALS_PATH = ROOT_DIR / "artifacts" / "up_mandi_arrivals_primary.parquet"
MANIFEST_PATH = ROOT_DIR / "artifacts" / "upag_features_manifest.json"
UPAG_LOOKUP_PARQUET = ROOT_DIR / "artifacts" / "upag_up_lookup.parquet"

MONTH_COLS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]

ENGINEERED_COLS = [
    "official_msp",
    "price_to_msp_ratio",
    "district_prev_year_production",
    "district_prev_year_yield",
    "is_harvest_month",
    "is_sowing_month",
    "normalized_arrival_per_market",
]

# Canonicalize the 19 Kisan OS UP district spelling variants to exact UPAG district names
UP_DISTRICT_ALIASES = {
    "ambedkarnagar": "Ambedkar Nagar",
    "badaun": "Budaun",
    "barabanki": "Bara Banki",
    "bhadohi(sant ravi nagar)": "Bhadohi",
    "bulandshahar": "Bulandshahr",
    "chitrakut": "Chitrakoot",
    "farukhabad": "Farrukhabad",
    "gautam budh nagar": "Gautam Buddha Nagar",
    "jalaun (orai)": "Jalaun",
    "kannuj": "Kannauj",
    "kanpur": "Kanpur Nagar",
    "khiri (lakhimpur)": "Kheri",
    "lakhimpur": "Kheri",
    "maharajganj": "Mahrajganj",
    "mau(maunathbhanjan)": "Mau",
    "pillibhit": "Pilibhit",
    "raebarelli": "Rae Bareli",
    "shravasti": "Shrawasti",
    "siddharth nagar": "Siddharthnagar",
}

# Agmarknet UP spelling variants -> canonical crosswalk agmarknet_commodity / calendar crop
COMMODITY_VARIANT_MAP = {
    "paddy(dhan)(common)": "Paddy(Common)",
    "paddy(dhan)(basmati)": "Paddy(Common)",
    "paddy(basmati)": "Paddy(Common)",
    "arhar (tur/red gram)(whole)": "Red gram/Arhar/Tur(whole)",
    "arhar(tur/red gram)(whole)": "Red gram/Arhar/Tur(whole)",
    "red gram": "Red gram/Arhar/Tur(whole)",
    "green gram (moong)(whole)": "Green Gram(Moong)(Whole)",
    "black gram (urd beans)(whole)": "Black Gram(Urd Beans)(Whole)",
}


def canonicalize_district(val: str) -> str:
    if pd.isna(val):
        return ""
    s = str(val).strip()
    return UP_DISTRICT_ALIASES.get(s.lower(), s)


def _normalize_crop_key(val: str) -> str:
    return re.sub(r"\s+", " ", str(val).strip().lower())


def load_crosswalk_lookup() -> dict[str, dict]:
    cc_path = CROSSWALK_DIR / "commodity_crosswalk.csv"
    cc = pd.read_csv(cc_path)
    by_norm = {}
    for row in cc.itertuples(index=False):
        entry = {
            "agmarknet_commodity": row.agmarknet_commodity,
            "upag_apy_crop": None if pd.isna(row.upag_apy_crop) else str(row.upag_apy_crop).strip(),
            "upag_msp_crop": None if pd.isna(row.upag_msp_crop) else str(row.upag_msp_crop).strip(),
            "upag_wpi_crop": None if pd.isna(row.upag_wpi_crop) else str(row.upag_wpi_crop).strip(),
            "msp_season": None if pd.isna(row.msp_season) else str(row.msp_season).strip(),
            "arrival_factor": np.nan
            if pd.isna(row.arrival_to_production_factor)
            else float(row.arrival_to_production_factor),
        }
        by_norm[_normalize_crop_key(row.agmarknet_commodity)] = entry

    # Bind spacing/Agmarknet variants cleanly to crosswalk rows
    for variant, target in COMMODITY_VARIANT_MAP.items():
        tkey = _normalize_crop_key(target)
        if tkey in by_norm:
            v_entry = dict(by_norm[tkey])
            # Basmati paddy maps to Grade 'A' paddy MSP if available
            if "basmati" in variant:
                v_entry["upag_msp_crop"] = "Paddy(F)/Grade'A'"
            by_norm[variant] = v_entry

    return by_norm


def build_msp_table() -> pd.DataFrame:
    msp = pd.read_csv(UPAG_DIR / "msp.csv.gz")
    msp = msp[(msp["Metric"] == "MSP") & (msp["UOM"] == "Rs/Qtl")].copy()
    msp = msp.dropna(subset=["Crop", "Year", "Value"]).copy()
    msp["crop_year_code"] = msp["Year"].astype(str).str.slice(0, 4).astype("int32")
    msp["upag_msp_crop"] = msp["Crop"].astype(str).str.strip()
    msp["official_msp"] = pd.to_numeric(msp["Value"], errors="coerce").astype("float32")
    # Deduplicate cleanly per crop-year
    msp = (
        msp.groupby(["upag_msp_crop", "crop_year_code"], as_index=False)["official_msp"]
        .mean()
        .astype({"official_msp": "float32"})
    )
    return msp


def build_up_apy_district_table() -> pd.DataFrame:
    apy = pd.read_csv(UPAG_DIR / "apy_district.csv.gz")
    # Strict UP filter via state crosswalk
    sc = pd.read_csv(CROSSWALK_DIR / "state_crosswalk.csv")
    up_states = set(sc.loc[sc["agmarknet_state"] == "Uttar Pradesh", "upag_state"].str.lower())
    apy = apy[apy["State"].astype(str).str.lower().isin(up_states)].copy()

    # Keep Production (Lakh Tonnes -> Tonnes) and Yield (Kg/Ha); prefer highest estimation cycle per key
    apy = apy[apy["Metric"].isin(["Production", "Yield"])].copy()
    apy["Crop Year Code"] = pd.to_numeric(apy["Crop Year Code"], errors="coerce")
    apy["Estimation Cycle Code"] = pd.to_numeric(apy["Estimation Cycle Code"], errors="coerce").fillna(0)
    apy = apy.dropna(subset=["Crop Year Code", "Value"]).copy()
    apy["crop_year_code"] = apy["Crop Year Code"].astype("int32")
    apy["upag_district"] = apy["District"].astype(str).str.strip()
    apy["upag_apy_crop"] = apy["Crop"].astype(str).str.strip()

    # Take latest estimation cycle per (district, crop, year, season, metric)
    idx_latest = apy.groupby(
        ["upag_district", "upag_apy_crop", "crop_year_code", "Season", "Metric"], sort=False
    )["Estimation Cycle Code"].idxmax()
    apy = apy.loc[idx_latest].copy()

    prod = apy[apy["Metric"] == "Production"].copy()
    prod["production_tonnes"] = pd.to_numeric(prod["Value"], errors="coerce") * 100_000.0
    prod_agg = (
        prod.groupby(["upag_district", "upag_apy_crop", "crop_year_code"], as_index=False)["production_tonnes"]
        .sum(min_count=1)
    )

    yld = apy[apy["Metric"] == "Yield"].copy()
    yld["yield_kg_ha"] = pd.to_numeric(yld["Value"], errors="coerce")
    yld_agg = (
        yld.groupby(["upag_district", "upag_apy_crop", "crop_year_code"], as_index=False)["yield_kg_ha"]
        .mean()
    )

    out = prod_agg.merge(yld_agg, on=["upag_district", "upag_apy_crop", "crop_year_code"], how="outer")
    out["production_tonnes"] = out["production_tonnes"].astype("float32")
    out["yield_kg_ha"] = out["yield_kg_ha"].astype("float32")
    return out


def build_up_crop_calendar_table() -> pd.DataFrame:
    cal = pd.read_csv(UPAG_DIR / "crop_calendar.csv.gz")
    up_cal = cal[cal["state"].astype(str).str.lower() == "uttar pradesh"].copy()

    records = []
    for row in up_cal.itertuples(index=False):
        crop = str(row.crops).strip()
        for m_idx, m_col in enumerate(MONTH_COLS, start=1):
            cell = getattr(row, m_col)
            if pd.isna(cell):
                continue
            s = str(cell)
            has_sow = "#3187B9" in s
            has_harv = "#9AC23C" in s
            if has_sow or has_harv:
                records.append({
                    "cal_crop": crop,
                    "month": np.int32(m_idx),
                    "is_sowing_month": 1.0 if has_sow else 0.0,
                    "is_harvest_month": 1.0 if has_harv else 0.0,
                })

    cal_df = pd.DataFrame(records)
    # Build full 12-month grid ONLY for crops present in UP crop calendar (strict NaN for unlisted crops)
    up_crops = sorted(up_cal["crops"].astype(str).str.strip().unique())
    grid = pd.MultiIndex.from_product([up_crops, range(1, 13)], names=["cal_crop", "month"]).to_frame(index=False)
    grid["month"] = grid["month"].astype("int32")

    if not cal_df.empty:
        agg = cal_df.groupby(["cal_crop", "month"], as_index=False)[
            ["is_sowing_month", "is_harvest_month"]
        ].max()
        grid = grid.merge(agg, on=["cal_crop", "month"], how="left")
    else:
        grid["is_sowing_month"] = 0.0
        grid["is_harvest_month"] = 0.0

    grid["is_sowing_month"] = grid["is_sowing_month"].fillna(0.0).astype("float32")
    grid["is_harvest_month"] = grid["is_harvest_month"].fillna(0.0).astype("float32")
    return grid


def build_normalized_arrivals_table(crosswalk_map: dict[str, dict]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Compute multi-frequency leak-free (total_arrivals * factor / active_markets) from weekly & monthly
    Agmarknet 2.0 primary arrivals:
      - Weekly:  avail_dt = observation_date + 1 day (strictly D-1 after week end, 14-day tolerance)
      - Monthly: avail_dt = MonthEnd(observation_date) + 1 day (strictly post-month-end, 45-day tolerance,
                 divided by 4.0 for weekly-equivalent scale fallback when weekly slice is absent)
    """
    empty_df = pd.DataFrame(columns=["avail_dt", "commodity", "normalized_arrival_per_market"])
    if not PRIMARY_ARRIVALS_PATH.exists():
        return empty_df, empty_df.copy()

    arr = pd.read_parquet(
        PRIMARY_ARRIVALS_PATH,
        columns=["observation_date", "canonical_market", "commodity", "arrival_quantity_tonnes"],
    )
    arr = arr.dropna(subset=["observation_date", "canonical_market", "commodity", "arrival_quantity_tonnes"]).copy()
    arr = arr.drop_duplicates(subset=["observation_date", "canonical_market", "commodity"], keep="last")

    # Mirror equivalent Agmarknet crop spellings symmetrically without overwriting native rows
    arrival_mirrors = {
        "Paddy(Dhan)(Common)": ["Paddy(Common)"],
        "Paddy(Common)": ["Paddy(Dhan)(Common)"],
        "Lentil (Masur)(Whole)": ["Lentil(Masur)(Whole)"],
        "Lentil(Masur)(Whole)": ["Lentil (Masur)(Whole)"],
        "Arhar (Tur/Red Gram)(Whole)": ["Red gram/Arhar/Tur(whole)"],
        "Red gram/Arhar/Tur(whole)": ["Arhar (Tur/Red Gram)(Whole)"],
    }
    mirror_frames = [arr]
    for src_crop, tgt_crops in arrival_mirrors.items():
        sub_m = arr[arr["commodity"] == src_crop]
        if sub_m.empty:
            continue
        for tc in tgt_crops:
            c_m = sub_m.copy()
            c_m["commodity"] = tc
            mirror_frames.append(c_m)
    if len(mirror_frames) > 1:
        arr = pd.concat(mirror_frames, ignore_index=True).drop_duplicates(
            subset=["observation_date", "canonical_market", "commodity"], keep="first"
        )

    def _get_factor(crop_name: str) -> float:
        entry = crosswalk_map.get(_normalize_crop_key(crop_name))
        if entry and pd.notna(entry["arrival_factor"]):
            return float(entry["arrival_factor"])
        return 1.0

    def _agg_granularity(sub_df: pd.DataFrame, is_monthly_gran: bool) -> pd.DataFrame:
        if sub_df.empty:
            return empty_df.copy()
        agg = (
            sub_df.groupby(["observation_date", "commodity"], as_index=False)
            .agg(
                total_arrivals=("arrival_quantity_tonnes", "sum"),
                active_markets=("canonical_market", "nunique"),
            )
        )
        agg = agg[agg["active_markets"] > 0].copy()
        factors = agg["commodity"].map(_get_factor).astype("float64")
        scale = 4.0 if is_monthly_gran else 1.0
        agg["normalized_arrival_per_market"] = (
            (agg["total_arrivals"] * factors) / (agg["active_markets"] * scale)
        ).astype("float32")
        rep_dt = pd.to_datetime(agg["observation_date"])
        if is_monthly_gran:
            agg["avail_dt"] = rep_dt + pd.offsets.MonthEnd(0) + pd.Timedelta(days=1)
        else:
            agg["avail_dt"] = rep_dt + pd.Timedelta(days=1)
        return (
            agg[["avail_dt", "commodity", "normalized_arrival_per_market"]]
            .sort_values("avail_dt")
            .reset_index(drop=True)
        )

    is_monthly = arr["observation_date"].astype(str).str.endswith("-01")
    wk_norm_df = _agg_granularity(arr.loc[~is_monthly], is_monthly_gran=False)
    mo_norm_df = _agg_granularity(arr.loc[is_monthly], is_monthly_gran=True)
    return wk_norm_df, mo_norm_df


def build_compact_upag_snapshot(
    msp_df: pd.DataFrame,
    apy_df: pd.DataFrame,
    cal_df: pd.DataFrame,
) -> None:
    """Persist compact UP-only UPAG baseline table (<2 MB) so GitHub Actions commits lightweight summary."""
    recent_apy = apy_df[apy_df["crop_year_code"] >= 2020].copy()
    recent_apy["table_type"] = "apy_district"
    msp_recent = msp_df[msp_df["crop_year_code"] >= 2020].copy()
    msp_recent["table_type"] = "msp"
    cal_copy = cal_df.copy()
    cal_copy["table_type"] = "crop_calendar"

    combined = pd.concat([recent_apy, msp_recent, cal_copy], ignore_index=True)
    UPAG_LOOKUP_PARQUET.parent.mkdir(parents=True, exist_ok=True)
    combined.to_parquet(UPAG_LOOKUP_PARQUET, index=False)


def enrich_batch(
    batch_df: pd.DataFrame,
    crosswalk_map: dict[str, dict],
    msp_df: pd.DataFrame,
    apy_df: pd.DataFrame,
    cal_df: pd.DataFrame,
    norm_arr_tables: tuple[pd.DataFrame, pd.DataFrame],
) -> pd.DataFrame:
    # Drop previously added engineered columns to remain 100% idempotent on rebuilds
    df = batch_df.drop(columns=[c for c in ENGINEERED_COLS if c in batch_df.columns]).copy()

    obs_dt = pd.to_datetime(df["observation_date"], errors="coerce")
    df["_obs_dt"] = obs_dt
    yr = obs_dt.dt.year
    mo = obs_dt.dt.month.astype("Int32")
    crop_year_code = np.where(mo >= 7, yr, yr - 1).astype("int32")
    df["_crop_year_code"] = crop_year_code
    df["_month"] = mo.astype("int32")

    # Map district and commodity cleanly using lookup series on unique keys (fast vectorized map)
    uniq_dists = df["district"].dropna().unique()
    dist_map = {d: canonicalize_district(d) for d in uniq_dists}
    df["_upag_district"] = df["district"].map(dist_map)

    uniq_crops = df["commodity"].dropna().unique()
    apy_crop_map = {}
    msp_crop_map = {}
    cal_crop_map = {}
    valid_cal_crops = set(cal_df["cal_crop"].unique())
    for c in uniq_crops:
        ck = _normalize_crop_key(c)
        entry = crosswalk_map.get(ck)
        if entry:
            apy_crop_map[c] = entry["upag_apy_crop"]
            msp_crop_map[c] = entry["upag_msp_crop"]
            # Calendar uses upag_apy_crop or upag_wpi_crop when present in UP calendar
            cand_cal = entry["upag_apy_crop"] or entry["upag_wpi_crop"]
            cal_crop_map[c] = cand_cal if cand_cal in valid_cal_crops else None
        else:
            apy_crop_map[c] = None
            msp_crop_map[c] = None
            cal_crop_map[c] = str(c).strip() if str(c).strip() in valid_cal_crops else None

    df["_upag_apy_crop"] = df["commodity"].map(apy_crop_map)
    df["_upag_msp_crop"] = df["commodity"].map(msp_crop_map)
    df["_cal_crop"] = df["commodity"].map(cal_crop_map)

    # 1. official_msp & price_to_msp_ratio
    df = df.merge(
        msp_df.rename(columns={"upag_msp_crop": "_upag_msp_crop", "crop_year_code": "_crop_year_code"}),
        on=["_upag_msp_crop", "_crop_year_code"],
        how="left",
    )
    df["official_msp"] = df["official_msp"].astype("float32")
    valid_msp = df["official_msp"].notna() & (df["official_msp"] > 0)
    df["price_to_msp_ratio"] = np.where(
        valid_msp,
        df["modal_price_per_quintal"] / df["official_msp"],
        np.nan,
    ).astype("float32")

    # 2. district_prev_year_production & district_prev_year_yield (strictly crop_year < obs crop_year via asof)
    df["_orig_idx"] = np.arange(len(df), dtype=np.int64)
    apy_for_asof = apy_df.sort_values("crop_year_code").rename(
        columns={
            "upag_district": "_upag_district",
            "upag_apy_crop": "_upag_apy_crop",
            "crop_year_code": "_apy_year_code",
            "production_tonnes": "district_prev_year_production",
            "yield_kg_ha": "district_prev_year_yield",
        }
    )
    # Match strictly previous finalized year (_apy_year_code <= _crop_year_code - 1)
    df["_prev_year_cap"] = (df["_crop_year_code"] - 1).astype("int32")

    has_apy_key = df["_upag_district"].notna() & df["_upag_apy_crop"].notna()
    left_apy = df.loc[has_apy_key, ["_orig_idx", "_upag_district", "_upag_apy_crop", "_prev_year_cap"]].sort_values(
        "_prev_year_cap"
    )
    joined_apy = pd.merge_asof(
        left_apy,
        apy_for_asof,
        left_on="_prev_year_cap",
        right_on="_apy_year_code",
        by=["_upag_district", "_upag_apy_crop"],
        direction="backward",
        allow_exact_matches=True,
    )
    df = df.merge(
        joined_apy[["_orig_idx", "district_prev_year_production", "district_prev_year_yield"]],
        on="_orig_idx",
        how="left",
    )
    df["district_prev_year_production"] = df["district_prev_year_production"].astype("float32")
    df["district_prev_year_yield"] = df["district_prev_year_yield"].astype("float32")

    # 3. is_harvest_month & is_sowing_month
    df = df.merge(
        cal_df.rename(columns={"cal_crop": "_cal_crop", "month": "_month"}),
        on=["_cal_crop", "_month"],
        how="left",
    )
    df["is_harvest_month"] = df["is_harvest_month"].astype("float32")
    df["is_sowing_month"] = df["is_sowing_month"].astype("float32")

    # 4. normalized_arrival_per_market (multi-frequency backward asof: weekly <=14d, monthly fallback <=45d)
    wk_norm_df, mo_norm_df = norm_arr_tables
    left_arr = df[["_orig_idx", "_obs_dt", "commodity"]].copy()
    left_arr["commodity"] = left_arr["commodity"].astype(str)
    left_arr = left_arr.sort_values("_obs_dt")

    if not wk_norm_df.empty:
        joined_wk = pd.merge_asof(
            left_arr,
            wk_norm_df.sort_values("avail_dt").rename(columns={"normalized_arrival_per_market": "_wk_norm"}),
            left_on="_obs_dt",
            right_on="avail_dt",
            by="commodity",
            direction="backward",
            tolerance=pd.Timedelta(days=14),
            allow_exact_matches=True,
        )
        df = df.merge(joined_wk[["_orig_idx", "_wk_norm"]], on="_orig_idx", how="left")
    else:
        df["_wk_norm"] = np.nan

    if not mo_norm_df.empty:
        joined_mo = pd.merge_asof(
            left_arr,
            mo_norm_df.sort_values("avail_dt").rename(columns={"normalized_arrival_per_market": "_mo_norm"}),
            left_on="_obs_dt",
            right_on="avail_dt",
            by="commodity",
            direction="backward",
            tolerance=pd.Timedelta(days=45),
            allow_exact_matches=True,
        )
        df = df.merge(joined_mo[["_orig_idx", "_mo_norm"]], on="_orig_idx", how="left")
    else:
        df["_mo_norm"] = np.nan

    df["normalized_arrival_per_market"] = (
        df["_wk_norm"].combine_first(df["_mo_norm"])
    ).astype("float32")
    df = df.drop(columns=["_wk_norm", "_mo_norm"])

    # Restore exact original row order and drop helper keys
    df = df.sort_values("_orig_idx").drop(
        columns=[
            "_orig_idx",
            "_obs_dt",
            "_crop_year_code",
            "_prev_year_cap",
            "_month",
            "_upag_district",
            "_upag_apy_crop",
            "_upag_msp_crop",
            "_cal_crop",
        ]
    ).reset_index(drop=True)
    return df


def verify_priority_crosswalks(crosswalk_map: dict[str, dict], cal_df: pd.DataFrame) -> list[dict]:
    priority = [
        "Potato",
        "Wheat",
        "Onion",
        "Tomato",
        "Rice",
        "Paddy(Common)",
        "Paddy(Dhan)(Common)",
        "Mustard",
        "Green Chilli",
    ]
    cal_crops = set(cal_df["cal_crop"].unique())
    rows = []
    for crop in priority:
        e = crosswalk_map.get(_normalize_crop_key(crop), {})
        cand_cal = (e.get("upag_apy_crop") or e.get("upag_wpi_crop")) if e else None
        cal_match = cand_cal if cand_cal in cal_crops else (crop if crop in cal_crops else None)
        rows.append({
            "commodity": crop,
            "upag_apy_crop": e.get("upag_apy_crop"),
            "upag_msp_crop": e.get("upag_msp_crop"),
            "calendar_crop": cal_match,
            "arrival_factor": None if (not e or pd.isna(e.get("arrival_factor"))) else e.get("arrival_factor"),
        })
    return rows


REQUIRED_LOCAL_UPAG_ASSETS = [
    UPAG_DIR / "msp.csv.gz",
    UPAG_DIR / "apy_district.csv.gz",
    UPAG_DIR / "apy_state.csv.gz",
    UPAG_DIR / "fci_procurement.csv.gz",
    UPAG_DIR / "crop_calendar.csv.gz",
    CROSSWALK_DIR / "commodity_crosswalk.csv",
    CROSSWALK_DIR / "state_crosswalk.csv",
]


def validate_local_upag_assets() -> dict[str, int]:
    """Fast-fail pre-flight check ensuring all 7 local UPAG/crosswalk assets exist and are non-empty."""
    missing = []
    empty = []
    sizes: dict[str, int] = {}
    for asset_path in REQUIRED_LOCAL_UPAG_ASSETS:
        if not asset_path.exists():
            missing.append(str(asset_path.relative_to(ROOT_DIR)))
        else:
            sz = asset_path.stat().st_size
            if sz <= 0:
                empty.append(str(asset_path.relative_to(ROOT_DIR)))
            else:
                sizes[str(asset_path.relative_to(ROOT_DIR))] = sz
    if missing or empty:
        raise FileNotFoundError(
            f"UPAG pre-flight validation failed. Missing={missing}, Empty(0B)={empty}. "
            "Restore tracked files from data/external_upag/."
        )
    return sizes


def main():
    parser = argparse.ArgumentParser(description="Enrich Kisan OS ML dataset with UPAG & debiased arrival features")
    parser.add_argument("--dry-run", action="store_true", help="Verify UPAG tables, crosswalks & sample join without modifying kisan_os_ml_ready.parquet")
    args = parser.parse_args()

    (ROOT_DIR / "artifacts").mkdir(parents=True, exist_ok=True)
    (ROOT_DIR / ".cache").mkdir(parents=True, exist_ok=True)

    asset_sizes = validate_local_upag_assets()
    print(f"[Pre-Flight] Verified {len(asset_sizes)}/7 local UPAG & crosswalk assets (non-zero bytes).")

    crosswalk_map = load_crosswalk_lookup()
    msp_df = build_msp_table()
    apy_df = build_up_apy_district_table()
    cal_df = build_up_crop_calendar_table()
    norm_arr_tables = build_normalized_arrivals_table(crosswalk_map)

    priority_check = verify_priority_crosswalks(crosswalk_map, cal_df)
    print(f"[UPAG] Loaded MSP={len(msp_df)} rows, UP APY_district={len(apy_df)} rows ({apy_df['upag_district'].nunique()} districts), UP crop_calendar={len(cal_df)} rows, norm_arrivals_weekly={len(norm_arr_tables[0])} rows, norm_arrivals_monthly={len(norm_arr_tables[1])} rows")
    print("[UPAG] Priority crop mapping:", json.dumps(priority_check, indent=2))

    build_compact_upag_snapshot(msp_df, apy_df, cal_df)

    if not ML_PARQUET_PATH.exists():
        manifest = {
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            "status": "bootstrap_lookup_only",
            "base_parquet_present": False,
            "total_rows": 0,
            "columns_added": ENGINEERED_COLS,
            "upag_up_districts": int(apy_df["upag_district"].nunique()),
            "priority_crosswalk": priority_check,
        }
        if not args.dry_run:
            MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
            MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"[UPAG] {ML_PARQUET_PATH.name} not present locally; saved compact UPAG lookup to {UPAG_LOOKUP_PARQUET} and bootstrap manifest.")
        return

    pf = pq.ParquetFile(ML_PARQUET_PATH)
    orig_rows = pf.metadata.num_rows

    if args.dry_run:
        sample_batch = next(pf.iter_batches(batch_size=25000)).to_pandas()
        enriched_sample = enrich_batch(sample_batch, crosswalk_map, msp_df, apy_df, cal_df, norm_arr_tables)
        cov = {c: round(float(enriched_sample[c].notna().mean() * 100), 2) for c in ENGINEERED_COLS}
        print(f"[UPAG Dry-Run] Sample batch rows preserved: {len(sample_batch)} -> {len(enriched_sample)}")
        print("[UPAG Dry-Run] Non-null coverage (%):", json.dumps(cov))
        return

    tmp_path = ML_PARQUET_PATH.with_suffix(".parquet.tmp")
    writer = None
    total_written = 0
    non_null_counts = {c: 0 for c in ENGINEERED_COLS}

    for rg_idx in range(pf.num_row_groups):
        batch_df = pf.read_row_group(rg_idx).to_pandas()
        enriched = enrich_batch(batch_df, crosswalk_map, msp_df, apy_df, cal_df, norm_arr_tables)
        total_written += len(enriched)
        for c in ENGINEERED_COLS:
            non_null_counts[c] += int(enriched[c].notna().sum())

        table = pa.Table.from_pandas(enriched, preserve_index=False)
        if writer is None:
            writer = pq.ParquetWriter(tmp_path, table.schema, compression="snappy")
        writer.write_table(table)
        print(f"[UPAG Enrich] Row group {rg_idx + 1}/{pf.num_row_groups}: {total_written:,}/{orig_rows:,} rows")

    if writer is not None:
        writer.close()

    if total_written != orig_rows:
        if tmp_path.exists():
            tmp_path.unlink()
        raise RuntimeError(f"Row count mismatch! Expected {orig_rows}, got {total_written}")

    os.replace(tmp_path, ML_PARQUET_PATH)

    coverage_pct = {c: round((non_null_counts[c] / total_written) * 100.0, 2) for c in ENGINEERED_COLS}
    manifest = {
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_rows": total_written,
        "columns_added": ENGINEERED_COLS,
        "non_null_coverage_pct": coverage_pct,
        "upag_up_districts": int(apy_df["upag_district"].nunique()),
        "priority_crosswalk": priority_check,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[UPAG Enrich] Complete! Wrote {total_written:,} rows cleanly. Coverage %: {coverage_pct}")


if __name__ == "__main__":
    main()
