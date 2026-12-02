# Experiment D — UPAG & Normalized Arrivals Walk-Forward Ablation Report

- **Generated:** `2026-12-02T12:30:32.645429+00:00`
- **Mode:** `FULL 5.17M PANEL` (`4,974,293` eligible rows)
- **Promotion Verdict:** **`PROMOTED`** — Exp D passed promotion gate (improved 2/2 OOT horizons, 0 regressions, generalization OK).

## 1. Walk-Forward & Out-of-Sample Holdout Comparison

| Horizon | Fold | Exp C MAE | Exp C RMSE | Exp C MAPE | Exp D MAE | Exp D RMSE | Exp D MAPE | MAPE Delta | Exp D DirAcc |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `t+7` | Fold 1 (2024 H1) | ₹159.44 | ₹322.31 | 6.56% | ₹161.64 | ₹323.03 | 6.59% | +0.03% | 51.43% |
| `t+7` | Fold 2 (2024 H2) | ₹182.72 | ₹361.48 | 6.20% | ₹184.02 | ₹361.84 | 6.27% | +0.07% | 51.19% |
| `t+7` | Fold 3 (2025 Full) | ₹146.76 | ₹341.01 | 6.13% | ₹146.32 | ₹341.78 | 6.11% | -0.02% | 51.03% |
| `t+7` | Holdout (2026 OOT) | ₹202.42 | ₹662.99 | 8.14% | ₹202.64 | ₹661.36 | 8.11% | -0.03% | 40.79% |
| `t+30` | Fold 1 (2024 H1) | ₹391.10 | ₹690.17 | 13.95% | ₹382.93 | ₹672.86 | 13.67% | -0.28% | 60.36% |
| `t+30` | Fold 2 (2024 H2) | ₹406.27 | ₹737.26 | 12.82% | ₹401.20 | ₹728.81 | 12.73% | -0.09% | 57.19% |
| `t+30` | Fold 3 (2025 Full) | ₹339.66 | ₹779.94 | 12.79% | ₹338.79 | ₹783.88 | 12.78% | -0.01% | 56.13% |
| `t+30` | Holdout (2026 OOT) | ₹318.44 | ₹826.10 | 14.71% | ₹315.61 | ₹809.99 | 14.38% | -0.33% | 51.28% |

## 2. Generalization Audit (2026 OOT Holdout: Train vs. Val vs. Test)

| Horizon | Model | Train MAPE | Val MAPE | Test MAPE | Abs Gap (Test - Train) | Best Iter |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `t+7` | Exp C Baseline | 5.42% | 5.94% | 8.14% | +2.72% | 486 |
| `t+7` | Exp D Candidate | 5.32% | 5.92% | 8.11% | +2.79% | 600 |
| `t+30` | Exp C Baseline | 9.15% | 10.80% | 14.71% | +5.56% | 299 |
| `t+30` | Exp D Candidate | 9.25% | 11.05% | 14.38% | +5.13% | 255 |

## 3. Priority UP Crops — 2026 OOT Holdout (`t+7` & `t+30`)

| Horizon | Crop | Count | Exp C MAPE | Exp D MAPE | Exp C RMSE | Exp D RMSE | MAPE Delta |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `t+7` | Potato | 22,135 | 13.80% | 12.99% | ₹114.24 | ₹110.25 | -0.81% |
| `t+7` | Wheat | 58,536 | 1.83% | 1.84% | ₹85.59 | ₹84.69 | +0.01% |
| `t+7` | Onion | 10,679 | 9.95% | 9.95% | ₹354.37 | ₹354.56 | +0.00% |
| `t+7` | Tomato | 12,007 | 15.97% | 15.69% | ₹378.71 | ₹377.69 | -0.28% |
| `t+7` | Rice | 9,766 | 10.45% | 10.57% | ₹1021.02 | ₹1017.17 | +0.12% |
| `t+7` | Mustard | 4,852 | 5.08% | 5.07% | ₹683.36 | ₹649.67 | -0.01% |
| `t+7` | Green Chilli | 11,674 | 13.20% | 13.28% | ₹657.16 | ₹656.94 | +0.08% |
| `t+30` | Potato | 16,852 | 33.29% | 29.29% | ₹215.26 | ₹196.21 | -4.00% |
| `t+30` | Wheat | 42,244 | 3.39% | 3.23% | ₹117.81 | ₹112.26 | -0.16% |
| `t+30` | Onion | 7,177 | 18.21% | 18.36% | ₹604.86 | ₹593.89 | +0.15% |
| `t+30` | Tomato | 8,047 | 25.56% | 27.15% | ₹503.19 | ₹522.62 | +1.59% |
| `t+30` | Rice | 6,049 | 11.61% | 11.45% | ₹1078.83 | ₹1070.37 | -0.16% |
| `t+30` | Mustard | 2,776 | 7.53% | 7.79% | ₹706.36 | ₹728.58 | +0.26% |
| `t+30` | Green Chilli | 7,942 | 26.68% | 27.54% | ₹973.83 | ₹988.26 | +0.86% |

## 4. Top-15 Feature Importances (`t+7` OOT Exp D)

| Rank | Feature (Gain) | Gain | UPAG? | Feature (Split) | Splits | UPAG? |
| ---: | :--- | ---: | :---: | :--- | ---: | :---: |
| 1 | `canonical_market` | 38162.1 |  | `canonical_market` | 10,054 |  |
| 2 | `commodity` | 30335.6 |  | `variety` | 4,042 |  |
| 3 | `variety` | 18493.6 |  | `commodity` | 3,213 |  |
| 4 | `weekofyear` | 15123.1 |  | `weekofyear` | 1,671 |  |
| 5 | `rolling_mean_7` | 13538.6 |  | `prod_belt_rain_30d` | 1,519 |  |
| 6 | `modal_price_per_quintal` | 12582.8 |  | `normalized_arrival_per_market` | 1,506 | Yes |
| 7 | `prod_belt_rain_30d` | 9605.7 |  | `modal_price_per_quintal` | 1,427 |  |
| 8 | `normalized_arrival_per_market` | 8412.2 | Yes | `rolling_mean_7` | 1,180 |  |
| 9 | `prod_belt_sm_root_7d` | 7639.9 |  | `prod_belt_sm_root_7d` | 1,085 |  |
| 10 | `lag_14` | 7383.2 |  | `district_crop_prev_median` | 876 |  |
| 11 | `district_crop_prev_median` | 6077.5 |  | `max_price_per_quintal` | 684 |  |
| 12 | `rolling_mean_30` | 5220.2 |  | `prod_belt_rain_norm_dev` | 642 |  |
| 13 | `month` | 5044.5 |  | `lag_14` | 619 |  |
| 14 | `prod_belt_rain_norm_dev` | 4542.3 |  | `lag_30` | 605 |  |
| 15 | `max_price_per_quintal` | 3811.9 |  | `water_balance_30d` | 584 |  |

## 4. Top-15 Feature Importances (`t+30` OOT Exp D)

| Rank | Feature (Gain) | Gain | UPAG? | Feature (Split) | Splits | UPAG? |
| ---: | :--- | ---: | :---: | :--- | ---: | :---: |
| 1 | `commodity` | 265918.9 |  | `canonical_market` | 3,928 |  |
| 2 | `weekofyear` | 153747.9 |  | `variety` | 1,892 |  |
| 3 | `canonical_market` | 135423.2 |  | `commodity` | 1,888 |  |
| 4 | `variety` | 117594.2 |  | `weekofyear` | 1,332 |  |
| 5 | `modal_price_per_quintal` | 85085.3 |  | `normalized_arrival_per_market` | 994 | Yes |
| 6 | `prod_belt_rain_30d` | 73772.1 |  | `prod_belt_rain_30d` | 796 |  |
| 7 | `rolling_mean_14` | 64860.6 |  | `modal_price_per_quintal` | 696 |  |
| 8 | `normalized_arrival_per_market` | 56706.8 | Yes | `prod_belt_sm_root_7d` | 543 |  |
| 9 | `prod_belt_sm_root_7d` | 45177.2 |  | `month` | 430 |  |
| 10 | `max_price_per_quintal` | 38431.3 |  | `lag_30` | 425 |  |
| 11 | `month` | 34796.0 |  | `max_price_per_quintal` | 286 |  |
| 12 | `rolling_mean_30` | 28659.5 |  | `prod_belt_rain_norm_dev` | 266 |  |
| 13 | `lag_30` | 25173.8 |  | `rolling_mean_7` | 257 |  |
| 14 | `lag_7` | 20560.0 |  | `rolling_mean_30` | 228 |  |
| 15 | `rolling_mean_7` | 20120.8 |  | `water_balance_30d` | 218 |  |
