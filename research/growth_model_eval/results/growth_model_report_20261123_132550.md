# ML Growth Prediction Model — Evaluation Report

**Run date:** 2026-11-23 13:26

## 1. Experimental setup (for reproducibility)

| Item | Value |
|---|---|
| Target | average fish weight 7 days ahead (g); models learn the gain, metrics are on weight |
| Features (9) | age_days, water_temp_c, dissolved_oxygen, ph, feed_kg_7days, species_encoded, pond_area_m2, survival_rate, current_avg_weight_g |
| Random seed | 42 |
| Cross-validation | k = 5 (KFold, shuffled) on synthetic data; GroupKFold by batch on real data |
| Real rows / batches in DB | 0 / 0 (0 GrowthRecords, 1 FishBatches) |
| Real rows used in training | NO |
| Synthetic rows | 300 |
| Real-row sample weight | 3.0 (rows are NOT duplicated) |
| Max gap between records | 30 days (gains rescaled linearly to the 7-day horizon) |

## 2. Data-source disclosure

⚠️ **only 0 usable real rows from 0 batch(es); need >= 10 rows from >= 2 batches. All reported metrics are therefore on SYNTHETIC data and must not be presented as real-world validation.**

State this in Methodology and Limitations. Section 3 must be described as a proof-of-concept on synthetic data, not as validation.

## 3. Synthetic data — k-fold cross-validation (mean ± std over folds)

| Model | R² | MAE (g) | RMSE (g) | Wilcoxon p vs. persistence |
|---|---|---|---|---|
| RandomForest | 0.9998 ± 0.0000 | 1.44 ± 0.11 | 1.74 ± 0.10 | <0.001 |
| GradientBoosting | 0.9999 ± 0.0000 | 1.37 ± 0.09 | 1.67 ± 0.08 | <0.001 |
| LinearRegression | 0.9999 ± 0.0001 | 1.23 ± 0.16 | 1.61 ± 0.26 | <0.001 |
| XGBoost | 0.9999 ± 0.0000 | 1.33 ± 0.10 | 1.63 ± 0.14 | <0.001 |
| Persistence (baseline) | 0.9846 ± 0.0000 | 17.19 ± 0.00 | 17.66 ± 0.00 | — |

Best by MAE: **LinearRegression**. R² close to 1 is expected here by construction: the targets are a deterministic function of species, age, temperature and DO plus ±15 % noise, and current weight together with age identifies the growth rate. It shows that the learners recover the generator — **not** real-world skill.

## 4. Real data

*Not available — see Section 2.*


## 5. Synthetic data specification

```json
{
  "generator": "numpy.random.default_rng",
  "seed": 42,
  "n_samples": 300,
  "horizon_days": 7,
  "feature_distributions": {
    "species_encoded": "Uniform{0,1,2,3}",
    "age_days": "UniformInt[10, 180)",
    "water_temp_c": "U(22.0, 32.0)",
    "dissolved_oxygen": "U(4.0, 9.0)",
    "ph": "U(6.5, 9.0)",
    "pond_area_m2": "U(200, 2000)",
    "survival_rate": "U(75, 99)",
    "feed_kg_7days": "U(1, 20)"
  },
  "base_daily_gain_g": {
    "tilapia": 3.5,
    "catfish": 2.8,
    "carp": 3.0,
    "other": 2.5
  },
  "temp_factor": "0.3 if T<18; 0.6 if T<22; 1.0 if T<=30; else 0.85",
  "do_factor": "min(DO/7, 1) if DO>=4 else 0.5",
  "daily_gain_g": "base_daily_gain * temp_factor * do_factor * U(0.85, 1.15)",
  "initial_weight_g": "U(5, 30)",
  "current_weight_g": "initial_weight + daily_gain * age_days",
  "target": "next_weight_g = current_weight_g + daily_gain_g * horizon_days (models are trained on gain = next - current; metrics are on weight)",
  "current_avg_weight_g": "feature = current_weight_g (derived above)",
  "features_without_causal_effect_by_construction": [
    "ph",
    "feed_kg_7days",
    "pond_area_m2",
    "survival_rate"
  ],
  "note": "Targets are generated from species, age, water temperature and DO only. High R2 on this data therefore demonstrates that the learners recover the generator, NOT real-world predictive skill."
}
```

## 6. Notes for the paper

- Cite the persistence baseline in every results table; a model that does not beat it has no value.
- No comparison with Costa et al. / Chen et al. is possible without their data or code; say so explicitly, or re-implement their method and run it on the same rows.
- Re-run this command as real GrowthRecords accumulate (needs >= 10 rows from >= 2 batches).
