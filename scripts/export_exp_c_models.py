#!/usr/bin/env python3
"""
scripts/export_exp_c_models.py
Train & serialize final production Exp C models (t+7 and t+30) into artifacts/models/.
"""

import sys
import time
from pathlib import Path

import joblib
import lightgbm as lgb
import numpy as np

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

from artifacts.models.feature_pipeline import (
    EXP_C_T7_FEATURES,
    EXP_C_T30_FEATURES,
    MODEL_T7_PATH,
    MODEL_T30_PATH,
    build_exp_c_panel,
)


def main():
    t0 = time.time()
    print("=== EXPORTING FINAL PRODUCTION EXP C MODELS (t+7 & t+30) ===")
    df = build_exp_c_panel()
    print(f"Loaded Exp C panel: {len(df):,} eligible rows.")

    categories = {
        col: df[col].cat.categories.tolist()
        for col in ["canonical_market", "commodity", "variety"]
    }

    seg_grp = df.groupby(["canonical_market", "commodity", "variety", "gap_segment_id"], sort=False)
    for h, feat_cols, out_path in [
        (7, EXP_C_T7_FEATURES, MODEL_T7_PATH),
        (30, EXP_C_T30_FEATURES, MODEL_T30_PATH),
    ]:
        df[f"target_price_{h}"] = seg_grp["modal_price_per_quintal"].shift(-h)
        sub = df[df[f"target_price_{h}"].notna()].copy()
        y = np.log(sub[f"target_price_{h}"].clip(lower=1.0) / sub["modal_price_per_quintal"].clip(lower=1.0)).values

        print(f"Training final Exp C t+{h} on {len(sub):,} rows ({len(feat_cols)} features)...")
        tm = time.time()
        model = lgb.LGBMRegressor(
            objective="huber",
            n_estimators=300,
            learning_rate=0.05,
            random_state=42,
            n_jobs=-1,
            importance_type="gain",
            verbose=-1,
        )
        model.fit(sub[feat_cols], y)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(
            {
                "model": model,
                "features": feat_cols,
                "categories": categories,
                "horizon": h,
                "trained_rows": int(len(sub)),
            },
            out_path,
            compress=3,
        )
        print(f"Saved {out_path} ({out_path.stat().st_size / (1024*1024):.2f} MB) in {time.time() - tm:.1f}s.")

    print(f"All production Exp C models exported in {time.time() - t0:.1f}s.")


if __name__ == "__main__":
    main()
