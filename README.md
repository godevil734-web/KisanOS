# KisanOS (KisanConnect) — Agricultural Supply Chain Platform & Mandi Price Forecasting ML System

> **Multi-sided Agri-Commerce Platform + Production Time-Series Machine Learning Engine for Uttar Pradesh (`state=34`) APMC Mandis**

KisanOS combines a full-stack agricultural supply chain marketplace (**Farmers, Local Aggregators, Industrial Buyers, Cold Storage Operators, Transporters, Admins**) with a leakage-free **LightGBM Multi-Horizon (`t+7` & `t+30`) Commodity Price Forecasting Pipeline** trained on **5.17M+ rows** of harmonized Uttar Pradesh mandi prices, primary Agmarknet arrivals, Open-Meteo ERA5/ERA5-Land agro-climatology, and Government of India UPAG crop/MSP tables.

---

## Table of Contents

1. [High-Level System Architecture](#-high-level-system-architecture)
2. [Repository Map (Every Folder & Key File)](#-repository-map)
3. [ML Pipeline End-to-End: Data Sourcing to Live Predictions](#-ml-pipeline-end-to-end)
   - [3.1 Canonical Market Governance & Hiatus Segmentation](#31-canonical-market-governance--hiatus-segmentation)
   - [3.2 Data Sources & Exact Ingestion Scripts](#32-data-sources--exact-ingestion-scripts)
   - [3.3 Feature Engineering (58 Features for t+7, 45 for t+30)](#33-feature-engineering)
   - [3.4 Model Architecture, Target Formulation & Walk-Forward Validation](#34-model-architecture-target-formulation--walk-forward-validation)
   - [3.5 Experimental Progression & Verified Benchmarks (Exp A → D)](#35-experimental-progression--verified-benchmarks-exp-a--d)
   - [3.6 Production Inference, Freshness Guards & Action Signals](#36-production-inference-freshness-guards--action-signals)
   - [3.7 Daily Ingestion → ML Bridge → Frontend CI/CD Loop](#37-daily-ingestion--ml-bridge--frontend-cicd-loop)
4. [Conversational AI & Marketplace Platform Layer](#-conversational-ai--marketplace-platform-layer)
5. [Local Setup Guide (For AI/ML & Full-Stack Contributors)](#-local-setup-guide)
6. [Suggested Next AI/ML Research Directions](#-suggested-next-aiml-research-directions)
7. [Governance Rules & Data Hygiene Invariants](#-governance-rules--data-hygiene-invariants)
8. [Advisory Disclaimer](#-advisory-disclaimer)

---

## 🏗 High-Level System Architecture

```text
┌──────────────────────────────────────────────────────────────────────────────────┐
│                          EXTERNAL DATA & GOVERNMENT APIS                         │
├──────────────────────┬──────────────────────┬─────────────────┬──────────────────┤
│  data.gov.in REST    │  Agmarknet 2.0 DMI   │ Open-Meteo ERA5 │  UPAG + CACP     │
│  (Resource 9ef84268) │  & Ashoka CEDA v1    │ Reanalysis      │  External Tables │
│  Daily UP Prices     │  Weekly/Monthly Tons │ 74 UP Districts │  MSP/APY/Calendar│
└──────────┬───────────┴──────────┬───────────┴────────┬────────┴────────┬─────────┘
           │                      │                    │                 │
           ▼                      ▼                    ▼                 ▼
┌──────────────────────┐ ┌────────────────────┐ ┌──────────────┐ ┌─────────────────┐
│ scripts/daily_sync.py│ │fetch_agmarknet_    │ │enrich_up_    │ │enrich_ml_upag_  │
│ up_daily_prices_     │ │primary.py / CEDA   │ │agro_weather  │ │features.py      │
│ history.parquet      │ │arrivals_primary.pq │ │.parquet      │ │upag_up_lookup.pq│
└──────────┬───────────┘ └──────────┬─────────┘ └──────┬───────┘ └────────┬────────┘
           │                        │                  │                  │
           ▼                        └────────┬─────────┴─────────┬────────┘
┌──────────────────────────────────────┐     │                   │
│ scripts/bridge_daily_prices_to_ml.py │     │ (Strictly D-1 / Backward merge_asof)
│ Bridges >2026-11-09 into 5.17M panel │     │                   │
└──────────────────┬───────────────────┘     ▼                   ▼
                   └────────────────► [ kisan_os_ml_ready.parquet ] (5,174,590 rows)
                                             │
                       ┌─────────────────────┴─────────────────────┐
                       ▼                                           ▼
     [ Offline Ablation & Promotion ]               [ Batch & Online Serving ]
     scripts/run_exp_d_upag.py                      scripts/generate_live_forecasts.py
     ──► artifacts/kisan_os_best_model.joblib       ──► frontend/public/data/live_forecasts.json
     ──► reports/EXP_D_UPAG_ABLATION.md             ──► artifacts/models/feature_pipeline.py (/api/ml-forecast)
                                                                   │
                                                                   ▼
                                                    React UI: MandiForecastCard.tsx
                                                    (SELL_NOW / HOLD / CRASH_WARNING / STALE_DATA guard)
```

---

## 📁 Repository Map

| Path | Role | Notes |
| :--- | :--- | :--- |
| `scripts/` | **All production ML, ETL, sync, ablation & batch inference Python scripts** | Core workspace for AI/ML work (`daily_sync.py`, `bridge_daily_prices_to_ml.py`, `run_exp_a..d`, `enrich_ml_upag_features.py`, `generate_live_forecasts.py`). |
| `artifacts/` | **Trained models, metrics JSONs, processed feature parquets & manifests** | Holds `kisan_os_best_model.joblib`, `models/feature_pipeline.py`, weather/arrival/UPAG parquets, and experiment metrics (`exp_a..d`). |
| `data/external_upag/` | **Compressed GoI UPAG CSVs & crosswalks** | `msp.csv.gz`, `apy_district.csv.gz`, `apy_state.csv.gz`, `crop_calendar.csv.gz`, `fci_procurement.csv.gz`, plus `crosswalks/`. |
| `step2_4_alias_dictionary.json` | **Frozen UP canonical market governance dictionary** | Maps raw/legacy/APMC market name variants → `213` unique canonical UP markets (`222` approved pairs across `74` districts). |
| `step2_3_excluded_52_pairs.csv` | **Quarantined ambiguous market pairs** | Audited out during Step 2 data governance. |
| `frontend/` | **React + TypeScript + Vite SPA** | Multi-role dashboards (`FarmerDashboard.tsx`, `AggregatorDashboard.tsx`, `BuyerDashboard.tsx`, `ColdStorageDashboard.tsx`, `TransporterDashboard.tsx`, `AdminDashboard.tsx`) + `MandiForecastCard.tsx` + static CDN bundle `public/data/live_forecasts.json`. |
| `backend/` | **Node.js + Express API server (`server.js`)** | Auth, PostgreSQL/in-memory DB (`db.js`), RBAC, matching/escrow, `historicalIngestionService.js`, `mandiService.js`, `geminiService.js`, and warm Python worker spawning `artifacts/models/feature_pipeline.py --serve` for `/api/ml-forecast`. |
| `ml-engine/` | **Standalone modular FastAPI ML microservice blueprint** | Decoupled FastAPI package structure designed for read-only PostgreSQL querying (`ml-engine/README.md`). |
| `.github/workflows/` | **Automated daily data + ML CI/CD pipelines** | `auto_sync.yml` (07:00 IST) & `ml_data_pipeline.yml` (20:00 IST). |
| `reports/` | **Generated ablation reports** | E.g., `reports/EXP_D_UPAG_ABLATION.md`. |
| `kisan_os_ml_ready.parquet` | **Master ML training/feature panel (`437 MB`, gitignored)** | Currently `5,174,590 rows × 32 cols` (`2021-01-01` → `2026-12-02`). |

---

## 🧠 ML Pipeline End-to-End

### 3.1 Canonical Market Governance & Hiatus Segmentation

Before training any model, historical UP (`state=34`) Agmarknet data underwent strict entity resolution and gap auditing to prevent cross-market entity drift and target leakage:

1. **Canonical Market Dictionary (`step2_4_alias_dictionary.json` & `.csv`):**
   - Historical mandi dumps frequently split or rename APMCs (`"Agra"` vs `"Agra APMC"`, `"Gautam Budh Nagar"` vs `"Gautam Buddha Nagar"`, etc.).
   - We freeze `222` audited raw-to-canonical mappings yielding **`213` unique `canonical_market` IDs** (e.g., `up::agra::khairagarh_apmc`, `up::lucknow::banthara_apmc`) across **`74` UP districts** and **`189` commodities**.
   - Unmatched market strings from daily live syncs are **never silently dropped**—they are quarantined into `artifacts/daily_unmatched_markets.json`.
   - **`is_high_gap_hub` & `ml_train_eligible`:** `4` Tier-1 long-gap hubs (`95,694` rows across `is_high_gap_hub`) are excluded from training via `ml_train_eligible == True` (`4,974,879` eligible rows out of `5,174,590` total).

2. **Hiatus & Gap-Segment Protection (`days_since_last_obs`, `is_post_hiatus`, `gap_segment_id`):**
   - Agricultural markets often stop reporting for weeks/months (seasonal crop shutdowns or portal outages). Computing `shift(-7)` or `rolling(7)` blindly across a 60-day gap leaks distant future prices as "7-day forecasts"!
   - In `kisan_os_ml_ready.parquet`, whenever consecutive observations within a `(canonical_market, commodity, variety)` series have **`days_since_last_obs >= 8.0`**, `is_post_hiatus` flips to `True` (`78,877` rows) and **`gap_segment_id` increments by `+1`**.
   - **Invariant:** All lags (`lag_7`, `lag_14`, `lag_30`), rolling means (`rolling_mean_7`, `rolling_mean_14`, `rolling_mean_30`), AND supervised forward targets (`shift(-7)`, `shift(-30)`) are strictly grouped within `(canonical_market, commodity, variety, gap_segment_id)`. Segment boundary rows (`~71k+` per horizon) are cleanly dropped rather than bridged across missing dates.

---

### 3.2 Data Sources & Exact Ingestion Scripts

Every dataset in KisanOS obeys two foundational rules:
- **Zero Synthetic Imputation:** Missing arrivals (`-`, blank, null) and missing horticulture MSP/APY remain strict `NaN`. LightGBM handles missing branches natively.
- **Strict Temporal Causality (`D-1` / Backward-Only):** No same-day future weather, future monthly arrivals, or future UPAG production values may leak into day-$t$ features.

#### Source 1: Historical & Live UP Mandi Spot Prices (`modal`, `min`, `max` ₹/Quintal)
- **Historical Base (`2021-01-01` → `2026-11-09`):** `5,173,996` UP rows normalized with canonical IDs, deterministic SHA-256 IDs (6-dimension dedupe key: `state, district, canonical_market, commodity, variety, observation_date`), lags, and segment IDs.
- **Live Daily Bulletin Collector ([`scripts/daily_sync.py`](scripts/daily_sync.py)):**
  - Queries the Government Open Data API (`https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070`) with `filters[state.keyword]=Uttar Pradesh`, `limit=500`, and `offset` pagination.
  - Enforces a client-side `state == "Uttar Pradesh"` filter, maps markets via `step2_4_alias_dictionary.json`, quarantines unmatched markets (`artifacts/daily_unmatched_markets.json`), saves UP-only snapshot to `artifacts/up_daily_prices_latest.parquet`, and **cumulatively upserts** historical daily increments into `artifacts/up_daily_prices_history.parquet` (`594` rows across `2026-12-01` & `2026-12-02` as of initial bridge).
- **Daily-to-ML Bridge ([`scripts/bridge_daily_prices_to_ml.py`](scripts/bridge_daily_prices_to_ml.py)):**
  - Bridges `> 2026-11-09` rows from `up_daily_prices_history.parquet` + `up_daily_prices_latest.parquet` into `kisan_os_ml_ready.parquet` atomically via `.parquet.tmp` swap.
  - Anchors `gap_segment_id` on historical `<= 2026-11-09` tail, applies the `days_since_last_obs >= 8.0` hiatus rule forward, recomputes within-segment `lag_7/14/30` and `rolling_mean_7/14/30`, keeps `arrival_quantity_tonnes = NaN`, and asserts `0` duplicate 5-keys before swapping.

#### Source 2: Genuine Market-Level Arrival Tonnages (`artifacts/up_mandi_arrivals_primary.parquet`)
- **Primary Source (`source_priority = 1`, `source_name = 'agmarknet_dmi_primary'`):**
  - [`scripts/fetch_agmarknet_primary.py`](scripts/fetch_agmarknet_primary.py) pulls official Directorate of Marketing & Inspection (DMI) / Agmarknet 2.0 JSON tables across years `2021–2026` using two tracks:
    - **Track A (Monthly Gap Fill):** `/v1/price-trend/wholesale-arrivals-monthly?report_mode=MarketwiseAll&commodity=<ID>&year=<YYYY>&month=<M>&state=34`
    - **Track B (Weekly Pull):** `/v1/price-trend/wholesale-arrivals-weekly?report_mode=MarketwiseAll&...&week=<W>&state=34` (up to week 4 per month)
  - Uses token-bucket rate pacing (`<= 34 req / 60s`, min spacing `1.65s + jitter`) to prevent HTTP 429 bans. Current size: **`1,239,547` rows** (`~94.7%` non-null arrival coverage on eligible training rows; `97.83%` on Wheat).
- **Secondary Fallback (`source_priority = 2`, `up_mandi_arrivals_ceda.parquet`):**
  - [`scripts/fetch_up_arrivals_ceda.py`](scripts/fetch_up_arrivals_ceda.py) / `fetch_all_up_arrivals_ceda.py` query Ashoka University CEDA Agmarknet API (`https://api.ceda.ashoka.edu.in/v1/agmarknet/...`, UP `census_state_id = 9`), yielding `716,372` rows.
- **Unification & Quarantining ([`scripts/build_up_arrivals.py`](scripts/build_up_arrivals.py)):**
  - Automatically quarantines state-aggregated files lacking a Market column (`data/arrivals_raw/quarantine/`), normalizes units to tonnes (`Quintals * 0.1`, `Kg * 0.001`), preserves `-` / negative / blank as `NaN`, and enforces strict `source_priority = 1` override over `2`.

#### Source 3: Open-Meteo ERA5 / ERA5-Land Gridded District Agro-Climatology
- [`scripts/fetch_up_historical_weather.py`](scripts/fetch_up_historical_weather.py) geocodes all **74 UP districts** (with explicit spelling overrides like `Badaun → Budaun`, `Raebarelli → Raebareli`, `Chitrakut → Chitrakoot`) and fetches daily `temperature_2m_max`, `temperature_2m_min`, `precipitation_sum`, `et0_fao_evapotranspiration`, and topsoil moisture (`soil_moisture_0_to_7cm_mean`).
- [`scripts/enrich_up_agro_weather.py`](scripts/enrich_up_agro_weather.py) appends deeper root-zone moisture (`soil_moisture_7_to_28cm_mean`), `shortwave_radiation_sum`, and `vapour_pressure_deficit_max` (`vpd_max`).
- Kept continuously up to date to today (`2026-12-02`, **`158,878` rows**) by `daily_sync.py`'s Open-Meteo `past_days=7` delta collector.
- **D-1 Join Alignment:** In `artifacts/models/feature_pipeline.py`, weather on `weather_date` receives `join_date = weather_date + 1 day` (`D-1` shift) before merging on `(district, observation_date)`—ensuring forecasts made on morning $t$ only see complete weather through day $t-1$.

#### Source 4: Government of India UPAG & CACP Policy Tables (`data/external_upag/`)
- Consumes compressed UPAG datasets (`msp.csv.gz`, `apy_district.csv.gz`, `crop_calendar.csv.gz`) joined through `commodity_crosswalk.csv`, `state_crosswalk.csv`, `UP_DISTRICT_ALIASES` (19 district spelling variants), and `COMMODITY_VARIANT_MAP` via [`scripts/enrich_ml_upag_features.py`](scripts/enrich_ml_upag_features.py).
- **Non-destructive parquet streaming:** Reads and updates `kisan_os_ml_ready.parquet` row-group by row-group (`6` row groups) into `kisan_os_ml_ready.parquet.tmp` and swaps atomically via `os.replace`.
- **Agronomic Conversions & Leakage Prevention:**
  - `official_msp`: Matched by UPAG crop + Indian agricultural crop-year (`July–June`, e.g., `2026-10` → crop year `2026`, `2026-03` → crop year `2025`). Strictly `NaN` for non-MSP horticultural crops (`Potato`, `Onion`, `Tomato`, `Green Chilli` — coverage `15.06%`).
  - `district_prev_year_production` & `district_prev_year_yield`: Strictly lags UPAG APY by `-1` crop year (`join_crop_year = obs_crop_year - 1`, `18.81%` coverage across `75` mapped UPAG districts) to eliminate current-season APY look-ahead leakage.
  - `is_sowing_month` / `is_harvest_month`: Binary indicators (`1.0`/`0.0`, `NaN` if unmapped, `40.0%` coverage) derived from UPAG state-level UP crop calendar (`crop_calendar.csv.gz`).
  - `normalized_arrival_per_market`: Sums `arrival_quantity_tonnes` adjusted by `arrival_to_production_factor` (notably **`0.67` out-turn factor for `Paddy(Common)` / `Paddy(Dhan)(Common)`** converting paddy arrivals to milled rice equivalent) divided by active reporting markets on that date, attached strictly via `D-1` backward `merge_asof` with `7`-day tolerance (`97.29%` non-null coverage!).

---

### 3.3 Feature Engineering

Model **`t7` uses `58` features** (`EXP_A_FEATURES` [21] + `AGRO_T7_COLS` [23] + `ARRIVAL_COLS` [7] + `UPAG_FEATURES` [7]).  
Model **`t30` uses `45` features**, intentionally pruning high-frequency short-term daily weather noise (`AGRO_T30_COLS` keeps `10` cumulative/slow-moving agro signals instead of `23`).

<details>
<summary><strong>Complete Feature Inventory (Click to expand all 58 features)</strong></summary>

1. **Core Price, Lags, Hiatus & Categorical Identity (`EXP_A_FEATURES` — 21 features):**
   - Current quote & intraday spread: `modal_price_per_quintal`, `min_price_per_quintal`, `max_price_per_quintal`, `price_spread` (`max - min`), `spread_ratio` (`price_spread / max(modal, 1)`)
   - Spatial benchmark: `district_crop_prev_median` (`shift(1)` prior observation date's median modal price across markets in the same district & crop)
   - Segment-safe temporal lags & rollings: `lag_7`, `lag_14`, `lag_30`, `rolling_mean_7`, `rolling_mean_14`, `rolling_mean_30`
   - Reporting cadence & gaps: `days_since_last_obs`, `is_post_hiatus`, `is_high_gap_hub`
   - Calendar & Native Categoricals: `month`, `dayofweek`, `weekofyear`, `canonical_market` (category), `commodity` (category), `variety` (category)

2. **D-1 Agro-Climate, Extremes & Production-Belt Signals (`AGRO_T7_COLS` — 23 features; `AGRO_T30_COLS` — 10 starred `★`):**
   - Daily observed: `temp_max`, `temp_min`, `diurnal_range`, `precipitation_sum`, `soil_moisture` (`0-7cm`), `et0`
   - Cumulative windows & water balance (`precipitation_sum - et0`): `rain_7d_sum`, `rain_30d_sum`★, `water_balance_7d`, `water_balance_30d`★
   - Agronomic stress counters: `heavy_rain_days_7d` (`>25mm`), `dry_spell_days`★ (consecutive `<1mm` days), `heat_stress_days_7d` (`>40°C`), `cold_stress_days_7d` (`<6°C`), `soil_moisture_7_to_28cm_7d`★, `vpd_7d_mean`, `radiation_7d_sum`
   - Expanding prior-year climate deviations (weekly district norms shifted by `1` year to remain leak-free): `rain_norm_dev`★, `sm_root_norm_dev`★, `vpd_norm_dev`★
   - Statewide UP production-belt spatial averages: `prod_belt_rain_30d`★, `prod_belt_sm_root_7d`★, `prod_belt_rain_norm_dev`★

3. **D-1 Primary Agmarknet Arrival Flows (`ARRIVAL_COLS` — 7 features via backward `merge_asof`):**
   - Weekly stream (`avail_dt = rep_dt + 1d`, `10d` tolerance): `arrival_last_weekly`, `arrival_lag_2w`, `arrival_roll_7d`, `arrival_roll_14d`, `arrival_roll_30d`, `arrival_shock_ratio` (`arrival_roll_7d / max(arrival_roll_30d / 4.0, 0.1)`)
   - Monthly stream (`avail_dt = MonthEnd + 1d`, `45d` tolerance): `arrival_prev_month_tonnes`

4. **UPAG Policy, Structural Supply & Normalized Arrivals (`UPAG_FEATURES` — 7 features):**
   - `official_msp`, `price_to_msp_ratio`, `district_prev_year_production`, `district_prev_year_yield`, `is_sowing_month`, `is_harvest_month`, `normalized_arrival_per_market`

</details>

---

### 3.4 Model Architecture, Target Formulation & Walk-Forward Validation

* **Model Class:** `lightgbm.LGBMRegressor` with **`objective="huber"`** (robust against sudden agricultural price spikes/outliers vs pure L2).
* **Log-Return Target Transformation:** Rather than predicting raw rupees directly (which struggles across ₹500/qtl Potato vs ₹10,000/qtl Garlic), the model predicts the log-return:
  $$y_{\text{target}} = \ln\left(\frac{P_{t+h}}{P_t}\right), \quad h \in \{7, 30\}$$
  And inference reconstructs prices via:
  $$\hat{P}_{t+h} = P_t \cdot \exp(\hat{y}_{\text{target}})$$
* **Regularized Hyperparameters (`run_exp_d_upag.py`):**
  - `learning_rate=0.05`, `num_leaves=63`, `min_child_samples=100`, `subsample=0.8`, `subsample_freq=1`, `colsample_bytree=0.8`, `reg_alpha=1.0`, `reg_lambda=5.0`, `early_stopping(stopping_rounds=40)` on a chronological validation slice right before each test fold.
* **Chronological Walk-Forward Splits (Zero Random Shuffling + Horizon Embargo):**
  - Training fit rows also enforce `target_date_h < es_val_start` and validation rows enforce `target_date_h < val_start` (**horizon embargo**), ensuring labels overlapping future splits are dropped:
    1. **Fold 1 (`2024 H1`):** Fit `< 2023-07-01` → ES Val `2023-07..2023-12` → Test `2024-01-01..2024-07-01`
    2. **Fold 2 (`2024 H2`):** Fit `< 2024-01-01` → ES Val `2024-01..2024-06` → Test `2024-07-01..2025-01-01`
    3. **Fold 3 (`2025 Full`):** Fit `< 2024-07-01` → ES Val `2024-07..2024-12` → Test `2025-01-01..2026-01-01`
    4. **Holdout (`2026 OOT`):** Fit `< 2025-07-01` → ES Val `2025-07..2025-12` → OOT Test `>= 2026-01-01` (`223,360` rows on `t+7`; `152,393` rows on `t+30`). Once promoted, the final serving bundle is retrained across all non-null supervised rows (`4,675,699` rows for `t+7` at `n_estimators=600`, `4,131,367` rows for `t+30` at `n_estimators=255`).

---

### 3.5 Experimental Progression & Verified Benchmarks (Exp A → D)

Every model change was gated by strict walk-forward ablation scripts (`scripts/`):

| Experiment | Script | What Changed |
| :--- | :--- | :--- |
| **Step 3 Baseline** | `train_step3_baseline.py` | Initial leak-free LightGBM baseline vs persistence baseline (`Naive MAE ₹146.38` vs `LGBM ₹156.18` before log-return + Huber loss!). |
| **Step 3B / Exp A** | `train_step3b_features.py` → `run_exp_a_horizons.py` | Switched to **log-return targets + Huber loss + spatial `district_crop_prev_median` + intraday spreads + multi-horizon `t+7`/`t+30`**. On 2026 OOT Holdout, **LightGBM beat naive Persistence RMSE by -₹27.65 on `t+7` (`₹664.76` vs `₹692.41`) and -₹53.23 on `t+30` (`₹805.56` vs `₹858.79`)**! |
| **Exp B & B2** | `run_exp_b_weather.py` → `run_exp_b2_agro_weather.py` | Added strictly `D-1` Open-Meteo ERA5 weather (`Exp B`), then pruned noisy daily weather on `t+30` and added root-zone soil moisture, VPD, drought streak, & UP production-belt aggregates (`Exp B2`). |
| **Exp C** | `run_exp_c_arrivals.py` | Added `D-1` Agmarknet 2.0 DMI primary arrivals (`up_mandi_arrivals_primary.parquet`) with weekly rolling totals + `arrival_shock_ratio` + monthly volume. Improved 2026 OOT MAE & RMSE over `B2`. |
| **Exp D (Promoted)** | `run_exp_d_upag.py` | Added the **7 UPAG + Normalized Arrival features**, hyperparameter regularization + early stopping, and an automated **Promotion Gate** comparing `Exp D` vs identically regularized `Exp C`. **`Exp D` passed `2/2` OOT horizons with zero overfitting regressions** and is serialized in `artifacts/kisan_os_best_model.joblib`. |

#### Promoted Model (`Exp D`) vs Baseline (`Exp C`) — Verified Results (`reports/EXP_D_UPAG_ABLATION.md`)

| Horizon | Split / Fold | Exp C RMSE | Exp D RMSE | Exp C MAPE | Exp D MAPE | MAPE Delta | Exp D DirAcc |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `t+7` | Fold 1 (2024 H1) | ₹322.31 | ₹323.03 | 6.56% | 6.59% | +0.03% | 51.43% |
| `t+7` | Fold 2 (2024 H2) | ₹361.48 | ₹361.84 | 6.20% | 6.27% | +0.07% | 51.19% |
| `t+7` | Fold 3 (2025 Full) | ₹341.01 | ₹341.78 | 6.13% | 6.11% | -0.02% | 51.03% |
| **`t+7`** | **Holdout (2026 OOT)** | **₹662.99** | **₹661.36** | **8.14%** | **8.11%** | **-0.03%** | **40.79%** *(+0.72%)* |
| `t+30` | Fold 1 (2024 H1) | ₹690.17 | ₹672.86 | 13.95% | 13.67% | -0.28% | 60.36% |
| `t+30` | Fold 2 (2024 H2) | ₹737.26 | ₹728.81 | 12.82% | 12.73% | -0.09% | 57.19% |
| `t+30` | Fold 3 (2025 Full) | ₹779.94 | ₹783.88 | 12.79% | 12.78% | -0.01% | 56.13% |
| **`t+30`** | **Holdout (2026 OOT)** | **₹826.10** | **₹809.99** | **14.71%** | **14.38%** | **-0.33%** | **51.28%** *(+1.46%)* |

**Priority UP Crops Breakdown (2026 OOT Holdout):**
- **`Potato` (`t+7` / `t+30`):** MAPE improved **`13.80% → 12.99%` (`-0.81%`)** on `t+7`, and **`33.29% → 29.29%` (`-4.00%`)** on `t+30` (`RMSE ₹215.26 → ₹196.21`)!
- **`Wheat`:** `1.84%` MAPE (`RMSE ₹84.69`) on `t+7`, `3.23%` MAPE (`RMSE ₹112.26`, `-0.16%` vs `Exp C`) on `t+30`.
- **`Tomato`:** `15.69%` MAPE (`-0.28%`) on `t+7`; **`Mustard`:** `5.07%` MAPE (`RMSE ₹683.36 → ₹649.67`); **`Rice` (`t+30`):** `11.45%` (`-0.16%`).
- **Top Features Discovered:** `canonical_market`, `commodity`, `variety`, `weekofyear`, `modal_price_per_quintal`, `prod_belt_rain_30d`, **`normalized_arrival_per_market` (#8 Gain / #5–#6 Splits across both horizons!)**, `prod_belt_sm_root_7d`, and `rolling_mean_7/14`.

---

### 3.6 Production Inference, Freshness Guards & Action Signals

Production inference runs in two synchronized paths sharing identical helper logic inside [`artifacts/models/feature_pipeline.py`](artifacts/models/feature_pipeline.py):
1. **Static CDN Batch Inference ([`scripts/generate_live_forecasts.py`](scripts/generate_live_forecasts.py)):** Generates `frontend/public/data/live_forecasts.json` (`~611 KB` compact JSON covering `18` target crops across canonical UP markets) for zero-latency static Vercel serving.
2. **Online Python Worker (`artifacts/models/feature_pipeline.py --serve` ↔ `backend/server.js` `/api/ml-forecast`):** Long-lived stdin/stdout JSON worker with an in-memory 500-entry TTL cache in Express.

#### Safety Guards Enforced Before Any Prediction Reaches Farmers
- **Dominant Modal Variety Selection (`select_dominant_latest_rows`):** Filters pairs with `< 30` eligible historical rows (`MIN_PAIR_HISTORY_ROWS = 30`). On a pair's latest `observation_date`, instead of alphabetical `.tail(1)` (which previously picked outlier `'Other'` quotes over dominant `'Common'`), it picks the **historically most frequent variety** on that date.
- **7-Day Freshness Guard (`MAX_OBSERVATION_AGE_DAYS = 7`):** Sparse mandis whose last government report is `> 7` days old are **blocked from emitting active forecasts** and flagged `{ available: false, reason: "STALE_DATA", as_of_date, age_days, last_observed_price }`. Currently in `live_forecasts.json`: **`191` active fresh forecasts** (`2026-12-01`..`2026-12-02` across `97` markets & `15` crops) and **`2,159` stale pairs explicitly flagged**.
- **Conservative Log-Return Stability Bounds (`clip_log_returns`):** Clamps predicted log-returns to **`[-0.35, +0.35]` (`t+7`)** and **`[-0.50, +0.50]` (`t+30`)** to prevent unstable extrapolation spikes on volatile horticultural crops.
- **Bilingual Frontend Smart Resolution (`api.ts` & `MandiForecastCard.tsx`):** Resolves market aliases & commodity synonyms (`Aloo → Potato`, `Sarson → Mustard`, `Paddy → Rice`), prioritizes active fresh markets in district fallback, renders an explicit amber `STALE_DATA` warning when a selected mandi has no arrival quote within 7 days, and offers a **1-click button to switch to an active fresh mandi in the same district**.
- **Farmer Decision Signals (`compute_actionable_signal`):**
  - `CRASH_WARNING`: `arrival_shock_ratio >= 1.5` OR `pred_t7 < 0.97 * cur` OR `pred_t30 < 0.95 * cur`
  - `HOLD`: `pred_t7 > 1.02 * cur` OR `pred_t30 > 1.03 * cur`
  - `SELL_NOW`: Otherwise (stable/near-peak realization)

---

### 3.7 Daily Ingestion → ML Bridge → Frontend CI/CD Loop

Two GitHub Actions workflows automate daily freshness without manual intervention:
1. **[`.github/workflows/auto_sync.yml`](.github/workflows/auto_sync.yml) (`01:30 UTC / 07:00 IST` daily):** Runs `python scripts/daily_sync.py` to pull morning `data.gov.in` UP prices, Open-Meteo `past_days=7` weather deltas, and primary Agmarknet arrivals, committing updated `<100 MB` parquets/manifests.
2. **[`.github/workflows/ml_data_pipeline.yml`](.github/workflows/ml_data_pipeline.yml) (`14:30 UTC / 20:00 IST` daily):** Restores the cached base `kisan_os_ml_ready.parquet` (`actions/cache`), then executes sequentially:
   1. `python scripts/daily_sync.py --time-budget-sec 900`
   2. `python scripts/bridge_daily_prices_to_ml.py`
   3. `python scripts/enrich_ml_upag_features.py`
   4. `python scripts/generate_live_forecasts.py`
   5. Commits updated parquets (`up_daily_prices_latest.parquet`, `up_daily_prices_history.parquet`, agro-weather, primary arrivals, UPAG lookup) + `frontend/public/data/live_forecasts.json` with `[skip ci]` and updates the cache.

---

## 🌾 Conversational AI & Marketplace Platform Layer

Beyond price forecasting, the Node.js + React application implements:
- **Kisan Saathi & Buyer Match Advisor ([`backend/services/geminiService.js`](backend/services/geminiService.js)):** Uses `@google/genai` (with deterministic fallback when `GEMINI_API_KEY` is unset) strictly under a **"Deterministic Backend = Single Source of Truth"** rule—Gemini explains and translates recommendations in Hindi/English without fabricating prices or overriding eligibility.
- **Agronomic Yield & CV Grading Endpoints ([`backend/services/forecastService.js`](backend/services/forecastService.js)):** Heuristic agronomic multiplier (`Area × Variety × Irrigation`) and a simulated CV produce grading demo endpoint *(note: rule-based/simulated—not the LightGBM price model)*.
- **Full-Stack Marketplace Workflows:** Role dashboards (`Farmer`, `Aggregator`, `Buyer`, `ColdStorage`, `Transporter`, `Admin`), 7-factor match engine, 3-way net realization & storage economics calculator (`netRealizationService.js`), escrow order state machine, and email/demo OTP authentication (`backend/.env.example`).

---

## 💻 Local Setup Guide

### Prerequisites
- **Python 3.11+** (tested on Python 3.11 CI & macOS Python 3.14)
- **Node.js 20+ & npm**
- *(For training/re-bridging full 5.17M panel)* `kisan_os_ml_ready.parquet` (`~437 MB`, gitignored due to GitHub's `100 MB` file limit — ask the repo owner for this file or pull from CI/storage).

### 1. Python ML & Data Environment
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install pandas pyarrow numpy joblib lightgbm scikit-learn pyyaml
```

Configure API keys in `backend/.env` (see `.env.example` & `backend/.env.example`):
```env
DATA_GOV_API_KEY=your-data-gov-in-api-key
DATA_GOV_RESOURCE_ID=9ef84268-d588-465a-a308-a864a43d0070
CEDA_API_KEY=optional-ceda-ashoka-key
GEMINI_API_KEY=optional-google-gemini-key
```

### 2. Inspect Data, Run Experiments & Regenerate Forecasts
```bash
# Quick check: run Exp D dry-run on the 7 priority UP crops (Potato, Wheat, Onion, Tomato, Rice, Mustard, Green Chilli)
python3 scripts/run_exp_d_upag.py --dry-run

# Run full Exp D vs Exp C walk-forward ablation + promotion gate (writes artifacts/kisan_os_best_model.joblib & reports/EXP_D_UPAG_ABLATION.md)
python3 scripts/run_exp_d_upag.py

# Run incremental daily sync + bridge into kisan_os_ml_ready.parquet + UPAG enrichment + batch inference
python3 scripts/daily_sync.py --max-arrival-crops 3
python3 scripts/bridge_daily_prices_to_ml.py --dry-run
python3 scripts/bridge_daily_prices_to_ml.py
python3 scripts/enrich_ml_upag_features.py
python3 scripts/generate_live_forecasts.py

# Test single-pair production online worker logic
python3 artifacts/models/feature_pipeline.py "up::agra::khairagarh_apmc" "Potato"
```

### 3. Run Backend + Frontend Web App
```bash
# Terminal 1 — Backend API (http://localhost:5001)
cd backend && npm install && node server.js

# Terminal 2 — Frontend React SPA (http://localhost:3000)
cd frontend && npm install && npm run dev
```

*(Frontend builds cleanly for Vercel via `cd frontend && npx tsc --noEmit && npm run build`, deployed via `vercel.json`.)*

---

## 🔬 Suggested Next AI/ML Research Directions

If you are picking up AI/ML R&D on KisanOS, here are the highest-leverage open problems grounded directly in our `2026 OOT` metrics:

1. **Conformal Prediction / Quantile Uncertainty Bands (`P10`, `P50`, `P90`):**
   - Currently the LightGBM models output point estimates (`objective="huber"`). Adding `objective="quantile"` models (already scaffolded in `ml-engine/models/supervised/`) + Conformal Calibration on the validation fold will give farmers confidence intervals (`₹520–₹590/qtl`) rather than a single point forecast.
2. **Improving Short-Horizon Directional Accuracy (`t+7` DirAcc = `40.79%`):**
   - `t+30` achieves `51.28%` DirAcc (and `60.36%` on Fold 1), whereas `t+7` hovers around `40.8%` due to noisy day-to-day zero-change / bid-ask bounce in APMC quotes. Explore a hybrid classifier/regressor or dead-zone directional objective around small price changes (`|Δ| < 1%`).
3. **Horticultural Features for Potato (`29.29%` `t+30` MAPE), Tomato (`15.69%` `t+7` MAPE), Onion & Green Chilli:**
   - These crops have `NaN` for `official_msp` and `district_prev_year_production` in UPAG tables. Engineering **cold-storage release seasonality, inter-mandi spatial price differentials** (e.g., Agra vs Azadpur/Kanpur hub spreads), and **regional cumulative degree-days / rainfall anomaly interactions** targets the largest remaining error slices.
4. **Ensemble Diversity (CatBoost / XGBoost / Temporal Fusion or PatchTST):**
   - Note that `run_exp_a_horizons.py` skipped CatBoost in Python 3.14 (`CATBOOST_AVAILABLE=False`). Training CatBoost / Neural Time-Series architectures in Python 3.11 alongside `Exp D` LightGBM for out-of-fold stacked ensembling is a clean next win.
5. **Cross-Variety Normalization & Unmatched Market Auto-Resolution:**
   - Investigate reconciling `Common` vs `Other` / `Desi` vs `Hybrid` variety basis differentials per mandi, and expanding `step2_4_alias_dictionary.json` (only through formal human audit!) for the `36` recurring daily unmatched UP market names logged in `artifacts/daily_unmatched_markets.json`.

---

## 🛡 Governance Rules & Data Hygiene Invariants

1. **Never modify frozen governance files un-audited:** `step2_4_alias_dictionary.json`, `step2_3_proposed_213_aliases.csv`, `step2_3_excluded_52_pairs.csv`, and `human_verification_workbook.csv` are read-only governance assets.
2. **Never fabricate `0` arrivals:** Missing arrivals in `up_mandi_arrivals_primary.parquet`, `kisan_os_ml_ready.parquet`, and daily bridged rows must remain strict `NaN`. Zero-filling confuses "mandi didn't report" with "zero supply arrived."
3. **Never drop raw backup sources:** Keep `artifacts/up_mandi_arrivals.parquet` and `artifacts/up_mandi_arrivals_ceda.parquet` intact as immutable source archives.
4. **Never commit files `> 100 MB`:** `kisan_os_ml_ready.parquet` (`437 MB`) and `kisan_os_ml_ready.csv` (`1.42 GB`) must stay gitignored.

---

## ⚖️ Advisory Disclaimer
Agricultural price forecasts, arrival shock indicators, and Sell/Hold advisories generated by KisanOS are statistical model estimates intended solely for informational decision support. No guaranteed market clearing prices or future profits are claimed.
