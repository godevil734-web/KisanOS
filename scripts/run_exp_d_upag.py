#!/usr/bin/env python3
"""
scripts/run_exp_d_upag.py
Experiment D — Controlled Walk-Forward Ablation & Promotion Gate for UPAG + Multi-Frequency Arrivals.

Compares identically parameterized, regularized LightGBM models:
  - Exp C Baseline: Original Exp A + Agro-Weather + Agmarknet Primary Arrivals
  - Exp D Candidate: Exp C Baseline + 7 UPAG / Normalized Arrival features
      (official_msp, price_to_msp_ratio, district_prev_year_production,
       district_prev_year_yield, is_sowing_month, is_harvest_month,
       normalized_arrival_per_market)

Enforces:
  - Strict chronological Train / Validation (early-stopping) / OOT Test splits
  - Native LightGBM NaN handling (zero synthetic 0-imputation)
  - Generalization-gap audit & strict OOT promotion gate -> artifacts/kisan_os_best_model.joblib
"""

import argparse
import gc
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error, mean_squared_error

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

from artifacts.models.feature_pipeline import (
    AGRO_T7_COLS,
    AGRO_T30_COLS,
    AGRO_WEATHER_PATH,
    ARRIVAL_COLS,
    ARRIVALS_PATH,
    DATA_PATH,
    EXP_A_FEATURES,
    attach_leak_free_arrivals,
    build_agro_weather_table,
    build_arrival_tables,
)

UPAG_FEATURES = [
    "official_msp",
    "price_to_msp_ratio",
    "district_prev_year_production",
    "district_prev_year_yield",
    "is_sowing_month",
    "is_harvest_month",
    "normalized_arrival_per_market",
]

PRIORITY_CROPS = [
    "Potato",
    "Wheat",
    "Onion",
    "Tomato",
    "Rice",
    "Mustard",
    "Green Chilli",
]

FOLDS = [
    {
        "name": "Fold 1 (2024 H1)",
        "es_val_start": "2023-07-01",
        "val_start": "2024-01-01",
        "val_end": "2024-07-01",
    },
    {
        "name": "Fold 2 (2024 H2)",
        "es_val_start": "2024-01-01",
        "val_start": "2024-07-01",
        "val_end": "2025-01-01",
    },
    {
        "name": "Fold 3 (2025 Full)",
        "es_val_start": "2024-07-01",
        "val_start": "2025-01-01",
        "val_end": "2026-01-01",
    },
    {
        "name": "Holdout (2026 OOT)",
        "es_val_start": "2025-07-01",
        "val_start": "2026-01-01",
        "val_end": "2099-12-31",
    },
]

RESULTS_JSON_PATH = ROOT_DIR / "artifacts" / "exp_d_results.json"
REPORT_MD_PATH = ROOT_DIR / "reports" / "EXP_D_UPAG_ABLATION.md"
PROMOTED_MODEL_PATH = ROOT_DIR / "artifacts" / "kisan_os_best_model.joblib"


def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray, current_price: np.ndarray) -> dict:
    valid_mask = (y_true > 0) & (~np.isnan(y_true)) & (~np.isnan(y_pred))
    yt = y_true[valid_mask]
    yp = y_pred[valid_mask]
    cp = current_price[valid_mask]
    if len(yt) == 0:
        return {"MAE": None, "RMSE": None, "MAPE": None, "WAPE": None, "DirAcc": None, "count": 0}
    mae = mean_absolute_error(yt, yp)
    rmse = float(np.sqrt(mean_squared_error(yt, yp)))
    mape = float(np.mean(np.abs((yt - yp) / yt)) * 100.0)
    wape = float((np.sum(np.abs(yt - yp)) / np.sum(np.abs(yt))) * 100.0)
    dir_acc = float(np.mean(np.sign(yt - cp) == np.sign(yp - cp)) * 100.0)
    return {
        "MAE": round(float(mae), 2),
        "RMSE": round(rmse, 2),
        "MAPE": round(mape, 2),
        "WAPE": round(wape, 2),
        "DirAcc": round(dir_acc, 2),
        "count": int(len(yt)),
    }


def build_exp_d_panel(dry_run: bool = False) -> pd.DataFrame:
    t0 = time.time()
    base_cols = [
        "id", "district", "canonical_market", "commodity", "variety", "observation_date",
        "modal_price_per_quintal", "min_price_per_quintal", "max_price_per_quintal",
        "days_since_last_obs", "is_post_hiatus", "gap_segment_id", "is_high_gap_hub",
        "ml_train_eligible", "lag_7", "lag_14", "lag_30",
        "rolling_mean_7", "rolling_mean_14", "rolling_mean_30",
    ] + UPAG_FEATURES

    filters = [("ml_train_eligible", "==", True)]
    if dry_run:
        filters.append(("commodity", "in", PRIORITY_CROPS))

    print(f"[Exp D] Loading {DATA_PATH.name} (dry_run={dry_run})...")
    df = pd.read_parquet(DATA_PATH, columns=base_cols, filters=filters)
    df = df.sort_values(
        by=["canonical_market", "commodity", "observation_date", "variety", "id"]
    ).reset_index(drop=True)

    df["price_spread"] = (df["max_price_per_quintal"] - df["min_price_per_quintal"]).astype("float32")
    df["spread_ratio"] = (df["price_spread"] / df["modal_price_per_quintal"].clip(lower=1.0)).astype("float32")

    dist_daily = (
        df.groupby(["district", "commodity", "observation_date"], as_index=False)["modal_price_per_quintal"]
        .median()
        .rename(columns={"modal_price_per_quintal": "_dist_day_median"})
        .sort_values(["district", "commodity", "observation_date"])
        .reset_index(drop=True)
    )
    dist_daily["district_crop_prev_median"] = dist_daily.groupby(["district", "commodity"], sort=False)[
        "_dist_day_median"
    ].shift(1).astype("float32")
    df = df.merge(
        dist_daily[["district", "commodity", "observation_date", "district_crop_prev_median"]],
        on=["district", "commodity", "observation_date"],
        how="left",
    )
    del dist_daily

    print("[Exp D] Joining D-1 Open-Meteo agro-weather...")
    w_join = build_agro_weather_table(AGRO_WEATHER_PATH)
    df = df.merge(
        w_join,
        left_on=["district", "observation_date"],
        right_on=["district", "join_date"],
        how="left",
    ).drop(columns=["join_date"])
    del w_join

    print("[Exp D] Joining D-1 primary Agmarknet arrivals...")
    wk_df, mo_df = build_arrival_tables(ARRIVALS_PATH)
    df = attach_leak_free_arrivals(df, wk_df, mo_df)
    del wk_df, mo_df

    date_series = pd.to_datetime(df["observation_date"])
    df["month"] = date_series.dt.month.astype("int32")
    df["dayofweek"] = date_series.dt.day_of_week.astype("int32")
    df["weekofyear"] = date_series.dt.isocalendar().week.astype("int32")

    # Cast float64 columns to float32 to minimize memory footprint while preserving exact NaNs
    for col in df.columns:
        if df[col].dtype == np.float64:
            df[col] = df[col].astype("float32")
    for col in ["canonical_market", "commodity", "variety"]:
        df[col] = df[col].astype("category")

    seg_grp = df.groupby(["canonical_market", "commodity", "variety", "gap_segment_id"], sort=False)
    for h in [7, 30]:
        df[f"target_price_{h}"] = seg_grp["modal_price_per_quintal"].shift(-h).astype("float32")
        df[f"target_date_{h}"] = seg_grp["observation_date"].shift(-h)

    gc.collect()
    print(f"[Exp D] Panel built: {len(df):,} eligible rows × {df.shape[1]} cols in {time.time() - t0:.1f}s")
    return df


def train_and_eval_model(
    fit_df: pd.DataFrame,
    es_val_df: pd.DataFrame,
    test_df: pd.DataFrame,
    features: list[str],
    t_col: str,
    n_estimators: int,
) -> tuple[lgb.LGBMRegressor, dict, np.ndarray]:
    y_fit = fit_df["target_log_ret"].values
    y_es = es_val_df["target_log_ret"].values

    model = lgb.LGBMRegressor(
        objective="huber",
        n_estimators=n_estimators,
        learning_rate=0.05,
        num_leaves=63,
        min_child_samples=100,
        subsample=0.8,
        subsample_freq=1,
        colsample_bytree=0.8,
        reg_alpha=1.0,
        reg_lambda=5.0,
        random_state=42,
        n_jobs=-1,
        verbose=-1,
    )
    model.fit(
        fit_df[features],
        y_fit,
        eval_set=[(es_val_df[features], y_es)],
        eval_metric="huber",
        callbacks=[lgb.early_stopping(stopping_rounds=40, verbose=False)],
    )

    def _pred_metrics(part_df: pd.DataFrame) -> tuple[dict, np.ndarray]:
        cur = part_df["modal_price_per_quintal"].values
        preds = cur * np.exp(model.predict(part_df[features]))
        return compute_metrics(part_df[t_col].values, preds, cur), preds

    # Compute train sample metrics on up to 500k rows for generalization audit without slow eval
    fit_eval_df = fit_df if len(fit_df) <= 500_000 else fit_df.iloc[-500_000:]
    m_train, _ = _pred_metrics(fit_eval_df)
    m_val, _ = _pred_metrics(es_val_df)
    m_test, test_preds = _pred_metrics(test_df)

    eval_bundle = {
        "best_iteration": int(model.best_iteration_ or n_estimators),
        "train": m_train,
        "validation": m_val,
        "test": m_test,
        "generalization_gap_mape": round(float((m_test["MAPE"] or 0.0) - (m_train["MAPE"] or 0.0)), 2),
        "generalization_gap_rmse": round(float((m_test["RMSE"] or 0.0) - (m_train["RMSE"] or 0.0)), 2),
    }
    return model, eval_bundle, test_preds


def extract_top_importances(model: lgb.LGBMRegressor, features: list[str], top_k: int = 15) -> dict:
    gain_vals = model.booster_.feature_importance(importance_type="gain")
    split_vals = model.booster_.feature_importance(importance_type="split")
    gain_sorted = sorted(zip(features, gain_vals), key=lambda x: x[1], reverse=True)[:top_k]
    split_sorted = sorted(zip(features, split_vals), key=lambda x: x[1], reverse=True)[:top_k]
    return {
        "top_15_gain": [
            {"feature": f, "gain": round(float(g), 2), "is_upag": f in UPAG_FEATURES}
            for f, g in gain_sorted
        ],
        "top_15_split": [
            {"feature": f, "split": int(s), "is_upag": f in UPAG_FEATURES}
            for f, s in split_sorted
        ],
    }


def evaluate_promotion_gate(results: dict) -> dict:
    """
    Promote Exp D only if it outperforms Exp C on OOT Holdout MAPE/RMSE
    without degrading either horizon materially or inflating generalization gap.
    """
    checks = {}
    improvements = 0
    regressions = 0
    overfit_flags = 0

    for h_key in ["horizon_7", "horizon_30"]:
        oot = results[h_key]["folds"]["Holdout (2026 OOT)"]
        c_test = oot["exp_c"]["test"]
        d_test = oot["exp_d"]["test"]

        mape_delta = round(float(d_test["MAPE"] - c_test["MAPE"]), 2)
        rmse_delta = round(float(d_test["RMSE"] - c_test["RMSE"]), 2)
        mae_delta = round(float(d_test["MAE"] - c_test["MAE"]), 2)
        dir_delta = round(float(d_test["DirAcc"] - c_test["DirAcc"]), 2)

        c_gap = abs(float(oot["exp_c"]["generalization_gap_mape"]))
        d_gap = abs(float(oot["exp_d"]["generalization_gap_mape"]))
        gen_ok = d_gap <= (c_gap + 0.50)

        beats_horizon = (mape_delta < 0) or (rmse_delta < 0 and mape_delta <= 0.05)
        regresses_horizon = (mape_delta > 0.10) or (rmse_delta > 3.0 and mape_delta > 0.05)

        if beats_horizon:
            improvements += 1
        if regresses_horizon:
            regressions += 1
        if not gen_ok:
            overfit_flags += 1

        checks[h_key] = {
            "exp_c_oot": c_test,
            "exp_d_oot": d_test,
            "mape_delta": mape_delta,
            "rmse_delta": rmse_delta,
            "mae_delta": mae_delta,
            "dir_acc_delta": dir_delta,
            "exp_c_abs_gen_gap_mape": round(c_gap, 2),
            "exp_d_abs_gen_gap_mape": round(d_gap, 2),
            "generalization_ok": gen_ok,
            "beats_horizon": beats_horizon,
        }

    promoted = (improvements >= 1) and (regressions == 0) and (overfit_flags == 0)
    reason = (
        f"Exp D passed promotion gate (improved {improvements}/2 OOT horizons, 0 regressions, generalization OK)."
        if promoted
        else f"Exp D rejected (improvements={improvements}, regressions={regressions}, overfit_flags={overfit_flags}); Exp C retained."
    )
    return {"promoted": promoted, "reason": reason, "horizon_checks": checks}


def write_markdown_report(payload: dict) -> None:
    REPORT_MD_PATH.parent.mkdir(parents=True, exist_ok=True)
    meta = payload["metadata"]
    gate = payload["promotion_gate"]
    lines = [
        "# Experiment D — UPAG & Normalized Arrivals Walk-Forward Ablation Report",
        "",
        f"- **Generated:** `{meta['date_executed_utc']}`",
        f"- **Mode:** `{'DRY-RUN' if meta['dry_run'] else 'FULL 5.17M PANEL'}` (`{meta['eligible_rows']:,}` eligible rows)",
        f"- **Promotion Verdict:** **`{'PROMOTED' if gate['promoted'] else 'REJECTED (Exp C Retained)'}`** — {gate['reason']}",
        "",
        "## 1. Walk-Forward & Out-of-Sample Holdout Comparison",
        "",
        "| Horizon | Fold | Exp C MAE | Exp C RMSE | Exp C MAPE | Exp D MAE | Exp D RMSE | Exp D MAPE | MAPE Delta | Exp D DirAcc |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for h_key in ["horizon_7", "horizon_30"]:
        h_label = h_key.replace("horizon_", "t+")
        for fname, fdata in payload["results"][h_key]["folds"].items():
            c = fdata["exp_c"]["test"]
            d = fdata["exp_d"]["test"]
            delta = round(d["MAPE"] - c["MAPE"], 2)
            sign = "+" if delta > 0 else ""
            lines.append(
                f"| `{h_label}` | {fname} | ₹{c['MAE']:.2f} | ₹{c['RMSE']:.2f} | {c['MAPE']:.2f}% | "
                f"₹{d['MAE']:.2f} | ₹{d['RMSE']:.2f} | {d['MAPE']:.2f}% | {sign}{delta:.2f}% | {d['DirAcc']:.2f}% |"
            )

    lines.extend([
        "",
        "## 2. Generalization Audit (2026 OOT Holdout: Train vs. Val vs. Test)",
        "",
        "| Horizon | Model | Train MAPE | Val MAPE | Test MAPE | Abs Gap (Test - Train) | Best Iter |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for h_key in ["horizon_7", "horizon_30"]:
        h_label = h_key.replace("horizon_", "t+")
        oot = payload["results"][h_key]["folds"]["Holdout (2026 OOT)"]
        for mkey, mname in [("exp_c", "Exp C Baseline"), ("exp_d", "Exp D Candidate")]:
            m = oot[mkey]
            lines.append(
                f"| `{h_label}` | {mname} | {m['train']['MAPE']:.2f}% | {m['validation']['MAPE']:.2f}% | "
                f"{m['test']['MAPE']:.2f}% | {m['generalization_gap_mape']:+.2f}% | {m['best_iteration']} |"
            )

    lines.extend([
        "",
        "## 3. Priority UP Crops — 2026 OOT Holdout (`t+7` & `t+30`)",
        "",
        "| Horizon | Crop | Count | Exp C MAPE | Exp D MAPE | Exp C RMSE | Exp D RMSE | MAPE Delta |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for h_key in ["horizon_7", "horizon_30"]:
        h_label = h_key.replace("horizon_", "t+")
        for crop, cdata in payload["results"][h_key]["holdout_priority_crops"].items():
            ec = cdata["exp_c"]
            ed = cdata["exp_d"]
            delta = round(ed["MAPE"] - ec["MAPE"], 2)
            lines.append(
                f"| `{h_label}` | {crop} | {ed['count']:,} | {ec['MAPE']:.2f}% | {ed['MAPE']:.2f}% | "
                f"₹{ec['RMSE']:.2f} | ₹{ed['RMSE']:.2f} | {delta:+.2f}% |"
            )

    for h_key in ["horizon_7", "horizon_30"]:
        h_label = h_key.replace("horizon_", "t+")
        imp = payload["results"][h_key]["feature_importances_oot"]
        lines.extend([
            "",
            f"## 4. Top-15 Feature Importances (`{h_label}` OOT Exp D)",
            "",
            "| Rank | Feature (Gain) | Gain | UPAG? | Feature (Split) | Splits | UPAG? |",
            "| ---: | :--- | ---: | :---: | :--- | ---: | :---: |",
        ])
        for idx in range(min(15, len(imp["top_15_gain"]), len(imp["top_15_split"]))):
            g = imp["top_15_gain"][idx]
            s = imp["top_15_split"][idx]
            lines.append(
                f"| {idx+1} | `{g['feature']}` | {g['gain']:.1f} | {'Yes' if g['is_upag'] else ''} | "
                f"`{s['feature']}` | {s['split']:,} | {'Yes' if s['is_upag'] else ''} |"
            )

    REPORT_MD_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Run Kisan OS Experiment D (UPAG + Multi-Frequency Arrivals)")
    parser.add_argument("--dry-run", action="store_true", help="Fast verification run on priority crops & 2026 OOT Holdout")
    args = parser.parse_args()

    t_start = time.time()
    n_estimators = 150 if args.dry_run else 600
    folds_to_run = [FOLDS[-1]] if args.dry_run else FOLDS

    df = build_exp_d_panel(dry_run=args.dry_run)
    results = {}

    for h in [7, 30]:
        t_col = f"target_price_{h}"
        d_col = f"target_date_{h}"
        agro_cols = AGRO_T7_COLS if h == 7 else AGRO_T30_COLS
        exp_c_feats = EXP_A_FEATURES + agro_cols + ARRIVAL_COLS
        exp_d_feats = exp_c_feats + UPAG_FEATURES

        print(f"\n================ EXP D ABLATION: t+{h} (Exp C={len(exp_c_feats)} vs Exp D={len(exp_d_feats)} features) ================")
        sub = df[df[t_col].notna()].copy()
        sub["target_log_ret"] = np.log(
            sub[t_col].clip(lower=1.0) / sub["modal_price_per_quintal"].clip(lower=1.0)
        ).astype("float32")

        fold_results = {}
        crop_breakdown = {}
        oot_importances = {}

        for f_info in folds_to_run:
            fname = f_info["name"]
            es_start = f_info["es_val_start"]
            v_start = f_info["val_start"]
            v_end = f_info["val_end"]

            fit_mask = sub[d_col] < es_start
            es_mask = (sub["observation_date"] >= es_start) & (sub[d_col] < v_start)
            test_mask = (sub["observation_date"] >= v_start) & (sub["observation_date"] < v_end)

            fit_df = sub[fit_mask]
            es_df = sub[es_mask]
            test_df = sub[test_mask]

            t_f = time.time()
            _, eval_c, preds_c = train_and_eval_model(
                fit_df, es_df, test_df, exp_c_feats, t_col, n_estimators
            )
            model_d, eval_d, preds_d = train_and_eval_model(
                fit_df, es_df, test_df, exp_d_feats, t_col, n_estimators
            )

            fold_results[fname] = {
                "exp_c": eval_c,
                "exp_d": eval_d,
                "elapsed_sec": round(time.time() - t_f, 1),
            }
            print(
                f"  {fname:<20} | ExpC: RMSE=₹{eval_c['test']['RMSE']:<6.2f} MAPE={eval_c['test']['MAPE']:<5.2f}% (gap={eval_c['generalization_gap_mape']:+.2f}%) | "
                f"ExpD: RMSE=₹{eval_d['test']['RMSE']:<6.2f} MAPE={eval_d['test']['MAPE']:<5.2f}% (gap={eval_d['generalization_gap_mape']:+.2f}%)"
            )

            if fname == "Holdout (2026 OOT)":
                oot_importances = extract_top_importances(model_d, exp_d_feats, top_k=15)
                y_test_p = test_df[t_col].values
                cur_test_p = test_df["modal_price_per_quintal"].values
                for crop in PRIORITY_CROPS:
                    cmask = test_df["commodity"].values == crop
                    if cmask.sum() == 0:
                        continue
                    crop_breakdown[crop] = {
                        "exp_c": compute_metrics(y_test_p[cmask], preds_c[cmask], cur_test_p[cmask]),
                        "exp_d": compute_metrics(y_test_p[cmask], preds_d[cmask], cur_test_p[cmask]),
                    }

        results[f"horizon_{h}"] = {
            "exp_c_feature_count": len(exp_c_feats),
            "exp_d_feature_count": len(exp_d_feats),
            "folds": fold_results,
            "holdout_priority_crops": crop_breakdown,
            "feature_importances_oot": oot_importances,
        }
        del sub
        gc.collect()

    promotion_gate = evaluate_promotion_gate(results)
    print(f"\n[Promotion Gate] promoted={promotion_gate['promoted']} | {promotion_gate['reason']}")

    if not args.dry_run and promotion_gate["promoted"]:
        print("[Promote] Training final full-panel Exp D models (t+7 & t+30) -> artifacts/kisan_os_best_model.joblib...")
        categories = {col: df[col].cat.categories.tolist() for col in ["canonical_market", "commodity", "variety"]}
        promoted_bundles = {}
        for h in [7, 30]:
            t_col = f"target_price_{h}"
            agro_cols = AGRO_T7_COLS if h == 7 else AGRO_T30_COLS
            feat_cols = EXP_A_FEATURES + agro_cols + ARRIVAL_COLS + UPAG_FEATURES
            sub = df[df[t_col].notna()].copy()
            y_all = np.log(sub[t_col].clip(lower=1.0) / sub["modal_price_per_quintal"].clip(lower=1.0)).astype("float32").values
            best_iter = results[f"horizon_{h}"]["folds"]["Holdout (2026 OOT)"]["exp_d"]["best_iteration"]
            final_model = lgb.LGBMRegressor(
                objective="huber",
                n_estimators=max(100, best_iter),
                learning_rate=0.05,
                num_leaves=63,
                min_child_samples=100,
                subsample=0.8,
                subsample_freq=1,
                colsample_bytree=0.8,
                reg_alpha=1.0,
                reg_lambda=5.0,
                random_state=42,
                n_jobs=-1,
                verbose=-1,
            )
            final_model.fit(sub[feat_cols], y_all)
            promoted_bundles[f"t{h}"] = {
                "model": final_model,
                "features": feat_cols,
                "categories": categories,
                "horizon": h,
                "trained_rows": int(len(sub)),
            }
            del sub
            gc.collect()

        PROMOTED_MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(
            {
                "experiment": "Exp D (UPAG + Multi-Frequency Arrivals)",
                "promoted_at_utc": datetime.now(timezone.utc).isoformat(),
                "promotion_gate": promotion_gate,
                "models": promoted_bundles,
            },
            PROMOTED_MODEL_PATH,
            compress=3,
        )
        print(f"[Promote] Saved {PROMOTED_MODEL_PATH} ({PROMOTED_MODEL_PATH.stat().st_size / (1024*1024):.2f} MB)")

    payload = {
        "metadata": {
            "experiment": "Experiment D — UPAG + Multi-Frequency Arrivals Ablation",
            "date_executed_utc": datetime.now(timezone.utc).isoformat(),
            "dry_run": args.dry_run,
            "eligible_rows": int(len(df)),
            "upag_features": UPAG_FEATURES,
            "priority_crops": PRIORITY_CROPS,
            "elapsed_seconds": round(time.time() - t_start, 1),
        },
        "promotion_gate": promotion_gate,
        "results": results,
    }

    if not args.dry_run:
        RESULTS_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
        RESULTS_JSON_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        write_markdown_report(payload)
        print(f"Saved {RESULTS_JSON_PATH} and {REPORT_MD_PATH} in {time.time() - t_start:.1f}s.")
    else:
        print(f"[Dry-Run Complete] Verified end-to-end pipeline in {time.time() - t_start:.1f}s.")


if __name__ == "__main__":
    main()
