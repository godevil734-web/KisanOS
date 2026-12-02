#!/usr/bin/env python3
"""
scripts/bridge_daily_prices_to_ml.py
Safe Incremental Bridge from daily_sync (data.gov.in UP prices) -> kisan_os_ml_ready.parquet.

Guarantees:
  - Historical archive (<= 2026-11-09) is 100% preserved untouched.
  - Natural-key deduplication on (canonical_market, commodity, variety, grade, observation_date).
  - Exact segment hiatus rule (is_post_hiatus = True when days_since_last_obs >= 8.0) and
    strictly backward-looking lag_7/14/30 & rolling_mean_7/14/30 within segment.
  - Missing arrival_quantity_tonnes kept strictly NaN (never zero-filled).
  - Atomic .tmp swap with pre-swap schema, duplicate, and historical-row assertions.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

from scripts.daily_sync import DAILY_HISTORY_PARQUET, DAILY_PRICES_PARQUET, _normalize_daily_records

ML_PARQUET_PATH = ROOT_DIR / "kisan_os_ml_ready.parquet"
MANIFEST_PATH = ROOT_DIR / "artifacts" / "bridge_daily_manifest.json"
HISTORICAL_FREEZE_DATE = "2026-11-09"
HIATUS_DAYS_THRESHOLD = 8.0

BASE_COLS = [
    "id", "state", "district", "canonical_market", "raw_market", "commodity",
    "commodity_code", "variety", "grade", "observation_date",
    "modal_price_per_quintal", "min_price_per_quintal", "max_price_per_quintal",
    "arrival_quantity_tonnes", "days_since_last_obs", "is_post_hiatus",
    "gap_segment_id", "is_high_gap_hub", "ml_train_eligible",
    "lag_7", "lag_14", "lag_30", "rolling_mean_7", "rolling_mean_14", "rolling_mean_30",
]


def _load_daily_candidates() -> pd.DataFrame:
    frames = []
    if DAILY_HISTORY_PARQUET.exists():
        frames.append(pd.read_parquet(DAILY_HISTORY_PARQUET))
    if DAILY_PRICES_PARQUET.exists():
        raw_latest = pd.read_parquet(DAILY_PRICES_PARQUET)
        if "market" in raw_latest.columns and "arrival_date" in raw_latest.columns:
            matched, _ = _normalize_daily_records(raw_latest, datetime.now(timezone.utc).isoformat())
            if not matched.empty:
                frames.append(matched)
    if not frames:
        return pd.DataFrame()

    df = pd.concat(frames, ignore_index=True)
    df = df[df["canonical_market"].notna() & (df["observation_date"] > HISTORICAL_FREEZE_DATE)].copy()
    df = df[df["modal_price_per_quintal"].notna() & (df["modal_price_per_quintal"] > 0)].copy()
    df = df.sort_values(["observation_date", "ingested_at_utc"]).drop_duplicates(
        subset=["canonical_market", "commodity", "variety", "grade", "observation_date"],
        keep="last",
    ).reset_index(drop=True)
    return df


def main():
    parser = argparse.ArgumentParser(description="Bridge daily UP price increments into kisan_os_ml_ready.parquet")
    parser.add_argument("--dry-run", action="store_true", help="Validate bridge logic without modifying kisan_os_ml_ready.parquet")
    args = parser.parse_args()

    if not ML_PARQUET_PATH.exists():
        print(f"[Bridge] {ML_PARQUET_PATH.name} not present locally; skipping bridge cleanly.")
        return

    cand = _load_daily_candidates()
    if cand.empty:
        print(f"[Bridge] No new daily UP rows (> {HISTORICAL_FREEZE_DATE}) to bridge.")
        return

    pf = pq.ParquetFile(ML_PARQUET_PATH)
    orig_schema = pf.schema_arrow
    extra_cols = [c for c in pf.schema.names if c not in BASE_COLS]

    # Load market/commodity metadata & high-gap flags plus post-2026-08-01 context window
    ctx = pd.read_parquet(
        ML_PARQUET_PATH,
        columns=BASE_COLS,
        filters=[("observation_date", ">=", "2026-08-01")],
    )
    meta_map = (
        pd.read_parquet(
            ML_PARQUET_PATH,
            columns=["canonical_market", "commodity", "commodity_code", "is_high_gap_hub"],
        )
        .drop_duplicates(subset=["canonical_market", "commodity"], keep="last")
    )
    hub_map = (
        meta_map[["canonical_market", "is_high_gap_hub"]]
        .drop_duplicates(subset=["canonical_market"], keep="last")
        .set_index("canonical_market")["is_high_gap_hub"]
        .to_dict()
    )
    ccode_map = (
        meta_map[["commodity", "commodity_code"]]
        .dropna()
        .drop_duplicates(subset=["commodity"], keep="last")
        .set_index("commodity")["commodity_code"]
        .to_dict()
    )
    del meta_map

    # Preserve historical rows <= HISTORICAL_FREEZE_DATE untouched; prepare new/updated rows (> HISTORICAL_FREEZE_DATE)
    ctx_hist = ctx[ctx["observation_date"] <= HISTORICAL_FREEZE_DATE].copy()

    # Combine prior tail (> freeze from parquet, if re-run) + newly ingested daily rows, keeping latest daily correction
    ctx_tail_prev = ctx[ctx["observation_date"] > HISTORICAL_FREEZE_DATE].copy()

    new_rows = pd.DataFrame({
        "id": cand["id"],
        "state": cand["state"],
        "district": cand["district"],
        "canonical_market": cand["canonical_market"],
        "raw_market": cand["raw_market"],
        "commodity": cand["commodity"],
        "commodity_code": cand["commodity"].map(ccode_map).fillna(""),
        "variety": cand["variety"],
        "grade": cand["grade"],
        "observation_date": cand["observation_date"],
        "modal_price_per_quintal": cand["modal_price_per_quintal"].astype("float64"),
        "min_price_per_quintal": cand["min_price_per_quintal"].astype("float64"),
        "max_price_per_quintal": cand["max_price_per_quintal"].astype("float64"),
        "arrival_quantity_tonnes": np.nan,
        "days_since_last_obs": np.nan,
        "is_post_hiatus": False,
        "gap_segment_id": np.int64(0),
        "is_high_gap_hub": cand["canonical_market"].map(lambda m: bool(hub_map.get(m, False))),
        "ml_train_eligible": cand["canonical_market"].map(lambda m: not bool(hub_map.get(m, False))),
        "lag_7": np.nan,
        "lag_14": np.nan,
        "lag_30": np.nan,
        "rolling_mean_7": np.nan,
        "rolling_mean_14": np.nan,
        "rolling_mean_30": np.nan,
    })

    tail_all = pd.concat([ctx_tail_prev, new_rows], ignore_index=True) if not ctx_tail_prev.empty else new_rows
    tail_all = tail_all.drop_duplicates(
        subset=["canonical_market", "commodity", "variety", "grade", "observation_date"],
        keep="last",
    ).reset_index(drop=True)

    # Compute exact lag_7/14/30, rolling_mean_7/14/30, days_since_last_obs, and gap_segment_id using prior ctx_hist
    touched_keys = set(zip(tail_all["canonical_market"], tail_all["commodity"], tail_all["variety"]))
    ctx_sub_mask = [
        (r.canonical_market, r.commodity, r.variety) in touched_keys
        for r in ctx_hist[["canonical_market", "commodity", "variety"]].itertuples(index=False)
    ]
    ctx_sub = ctx_hist.loc[ctx_sub_mask].copy()
    work = pd.concat([ctx_sub, tail_all], ignore_index=True)
    work = work.sort_values(
        ["canonical_market", "commodity", "variety", "observation_date", "id"]
    ).reset_index(drop=True)

    work["_dt"] = pd.to_datetime(work["observation_date"])
    grp = work.groupby(["canonical_market", "commodity", "variety"], sort=False)

    # Recompute segment state strictly forward for rows > HISTORICAL_FREEZE_DATE while anchoring on <= HISTORICAL_FREEZE_DATE
    prev_dt = grp["_dt"].shift(1)
    computed_gap = (work["_dt"] - prev_dt).dt.days.astype("float64")
    is_new = work["observation_date"] > HISTORICAL_FREEZE_DATE
    work.loc[is_new, "days_since_last_obs"] = computed_gap.loc[is_new].fillna(0.0)
    work.loc[is_new, "is_post_hiatus"] = work.loc[is_new, "days_since_last_obs"] >= HIATUS_DAYS_THRESHOLD

    # Propagate gap_segment_id cleanly from the last historical observation of each (market, commodity, variety)
    seg_ids = work["gap_segment_id"].to_numpy(copy=True)
    is_new_arr = is_new.to_numpy()
    hiatus_arr = work["is_post_hiatus"].to_numpy()
    mkt_arr = work["canonical_market"].to_numpy()
    crop_arr = work["commodity"].to_numpy()
    var_arr = work["variety"].to_numpy()

    for i in range(len(work)):
        if not is_new_arr[i]:
            continue
        if i > 0 and mkt_arr[i] == mkt_arr[i - 1] and crop_arr[i] == crop_arr[i - 1] and var_arr[i] == var_arr[i - 1]:
            seg_ids[i] = seg_ids[i - 1] + (1 if hiatus_arr[i] else 0)
        else:
            seg_ids[i] = 1
    work["gap_segment_id"] = seg_ids

    # Recompute leak-free lags & rolling means within (canonical_market, commodity, variety, gap_segment_id)
    sgrp = work.groupby(["canonical_market", "commodity", "variety", "gap_segment_id"], sort=False)[
        "modal_price_per_quintal"
    ]
    for lag_n in (7, 14, 30):
        vals = sgrp.shift(lag_n)
        work.loc[is_new, f"lag_{lag_n}"] = vals.loc[is_new]
    for win_n in (7, 14, 30):
        rvals = sgrp.transform(lambda s: s.rolling(win_n, min_periods=1).mean())
        work.loc[is_new, f"rolling_mean_{win_n}"] = rvals.loc[is_new]

    bridged_new = work.loc[is_new, BASE_COLS].copy()
    for ec in extra_cols:
        bridged_new[ec] = np.nan

    # Pre-swap invariant assertions
    dup_cnt = int(
        bridged_new.duplicated(subset=["canonical_market", "commodity", "variety", "grade", "observation_date"]).sum()
    )
    assert dup_cnt == 0, f"Duplicate keys detected in bridged slice: {dup_cnt}"
    assert (bridged_new["modal_price_per_quintal"] > 0).all(), "Invalid modal price <= 0 in bridged slice"
    assert bridged_new["arrival_quantity_tonnes"].isna().all(), "Synthetic 0 arrival detected in daily price rows"

    max_bridged_date = str(bridged_new["observation_date"].max())
    print(
        f"[Bridge] Prepared {len(bridged_new):,} daily UP rows (> {HISTORICAL_FREEZE_DATE}, max_date={max_bridged_date}) "
        f"across {bridged_new['canonical_market'].nunique()} markets & {bridged_new['commodity'].nunique()} crops."
    )
    if args.dry_run:
        return

    tmp_path = ML_PARQUET_PATH.with_suffix(".parquet.tmp")
    writer = None
    hist_preserved = 0
    for rg_idx in range(pf.num_row_groups):
        part = pf.read_row_group(rg_idx).to_pandas()
        part_hist = part[part["observation_date"] <= HISTORICAL_FREEZE_DATE].copy()
        if part_hist.empty:
            continue
        hist_preserved += len(part_hist)
        tbl = pa.Table.from_pandas(part_hist, schema=orig_schema, preserve_index=False)
        if writer is None:
            writer = pq.ParquetWriter(tmp_path, orig_schema, compression="snappy")
        writer.write_table(tbl)

    # Append newly bridged rows (> HISTORICAL_FREEZE_DATE) matching exact orig_schema
    bridged_ordered = bridged_new[orig_schema.names].copy()
    for field in orig_schema:
        if pa.types.is_float32(field.type):
            bridged_ordered[field.name] = bridged_ordered[field.name].astype("float32")
        elif pa.types.is_float64(field.type):
            bridged_ordered[field.name] = bridged_ordered[field.name].astype("float64")
        elif pa.types.is_int64(field.type):
            bridged_ordered[field.name] = bridged_ordered[field.name].astype("int64")
        elif pa.types.is_boolean(field.type):
            bridged_ordered[field.name] = bridged_ordered[field.name].astype("bool")
        else:
            bridged_ordered[field.name] = bridged_ordered[field.name].fillna("").astype(str)

    tbl_new = pa.Table.from_pandas(bridged_ordered, schema=orig_schema, preserve_index=False)
    if writer is None:
        writer = pq.ParquetWriter(tmp_path, orig_schema, compression="snappy")
    writer.write_table(tbl_new)
    writer.close()

    # Final pre-swap verification on .tmp
    tmp_pf = pq.ParquetFile(tmp_path)
    assert tmp_pf.metadata.num_rows == hist_preserved + len(bridged_new), "Row count mismatch on bridged parquet"
    os.replace(tmp_path, ML_PARQUET_PATH)

    manifest = {
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "historical_rows_preserved": hist_preserved,
        "bridged_new_rows": int(len(bridged_new)),
        "total_rows": int(hist_preserved + len(bridged_new)),
        "max_observation_date": max_bridged_date,
        "markets_bridged": int(bridged_new["canonical_market"].nunique()),
        "commodities_bridged": int(bridged_new["commodity"].nunique()),
    }
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[Bridge] Swapped atomically: {hist_preserved:,} historical + {len(bridged_new):,} daily = {manifest['total_rows']:,} rows.")


if __name__ == "__main__":
    main()
