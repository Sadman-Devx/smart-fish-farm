# ML Growth Prediction Model — Comparison Report

**Run date:** 2026-07-24 14:40

## Data source disclosure

- Real `FishBatch` records in database: 1
- Real `GrowthRecord` entries in database: 0

⚠️ **Real data volume is below the >=10-sample threshold** used by `ml_prediction.py`, so training fell back to **100% synthetic data** (domain-informed random ranges, not measured observations). State this explicitly in the paper's methodology/limitations section — do not present these numbers as validated against real farm data. As real usage accumulates, re-run this command for a stronger result.

## Model Comparison Results

```
models: [{'name': 'Random Forest', 'r2': 0.9174, 'mae': 32.63, 'rmse': 43.02}, {'name': 'Gradient Boosting', 'r2': 0.9398, 'mae': 27.13, 'rmse': 36.62}, {'name': 'Linear Regression', 'r2': 0.8914, 'mae': 38.56, 'rmse': 49.18}, {'name': 'XGBoost', 'r2': 0.9219, 'mae': 32.33, 'rmse': 42.23}]
best_model: Gradient Boosting
dataset_info: {'real_samples': 0, 'synthetic_samples': 300, 'total_samples': 300, 'features': 8, 'feature_names': ['age_days', 'water_temp_c', 'dissolved_oxygen', 'ph', 'feed_kg_7days', 'species_encoded', 'pond_area_m2', 'survival_rate']}
```

## Feature Set (from ml_prediction.py)

| Feature | Description |
|---|---|
| age_days | Days since stocking |
| biomass_kg | Current total pond biomass |
| current_avg_weight_g | Latest average fish weight |
| water_temp_c | Water temperature |
| dissolved_oxygen | Dissolved oxygen level |
| ph | Water pH |
| feed_kg_7days | Feed given over trailing 7 days |
| species_encoded | Fish species (encoded) |
| pond_area_m2 | Pond surface area |
| survival_rate | Current survival rate |

**Target variable:** `next_weight_g` (predicted average fish weight)

## Notes for the paper

- Report both R², MAE, and RMSE per model (see raw result dict above) — a single metric alone invites reviewer pushback.
- If synthetic-data-only (see disclosure above), frame this explicitly as a proof-of-concept validation, with real-world validation identified as future work once sufficient production data accumulates.
