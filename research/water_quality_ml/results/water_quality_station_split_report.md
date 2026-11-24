# Water-quality risk classifier — station-aware evaluation

**Status: independent research experiment, not integrated into the AquaSmart platform.**

## 1. Data and cleaning

| Step | Rows |
|---|---|
| raw_rows | 74,796 |
| after_dropna_and_timestamp_parse | 74,669 |
| after_dedup | 74,669 |
| after_sanity_filter | 74,657 |

Implausible values still present after the filter: {'DO > 20 mg/L': 4219, 'TEMP > 40 C': 3010, 'max DO': 25.49759, 'max TEMP': 45.4995}.

| Station (pond) | Rows | Share labelled risky |
|---|---|---|
| station1 | 23,773 | 3.7% |
| station2 | 25,449 | 3.6% |
| station3 | 25,435 | 45.6% |

Pond prevalence differs by more than 10x, so a random split that mixes ponds is not a test of generalisation.

## 2. How explainable is the label?

Majority-class accuracy: 0.821.

- 3-feature (platform schema): depth-3 decision tree accuracy = 0.873
- 7-feature (original): depth-3 decision tree accuracy = 0.904

Depth-3 tree on the 7 features (the label is essentially a threshold rule on manganese/nitrate, which the platform does not measure):

```
|--- MANGANESE(mg/l) <= 1.00
|   |--- NITRATE(PPM) <= 44.14
|   |   |--- DO <= 20.10
|   |   |   |--- class: 0
|   |   |--- DO >  20.10
|   |   |   |--- class: 1
|   |--- NITRATE(PPM) >  44.14
|   |   |--- NITRATE(PPM) <= 65.81
|   |   |   |--- class: 0
|   |   |--- NITRATE(PPM) >  65.81
|   |   |   |--- class: 1
|--- MANGANESE(mg/l) >  1.00
|   |--- DO <= 2.93
|   |   |--- TURBIDITY <= 18.61
|   |   |   |--- class: 1
|   |   |--- TURBIDITY >  18.61
|   |   |   |--- class: 1
|   |--- DO >  2.93
|   |   |--- MANGANESE(mg/l) <= 1.03
|   |   |   |--- class: 0
|   |   |--- MANGANESE(mg/l) >  1.03
|   |   |   |--- class: 1
```

## 3. Results (mean ± std over folds/repeats; decision threshold 0.5)

Convention: precision/recall/F1 are 0 when undefined (sklearn `zero_division=0`); FDR is omitted from the mean for folds where the model raised no alarm. LOSO means hide a very bimodal outcome — read the per-pond table below it.

### A. random 80/20

| Features | Model | Folds | Precision | Recall | F1 | MCC | ROC-AUC | FPR | FDR |
|---|---|---|---|---|---|---|---|---|---|
| 3-feature (platform schema) | RandomForest | 3 | 0.647 ± 0.002 | 0.772 ± 0.006 | 0.704 ± 0.002 | 0.636 ± 0.002 | 0.907 ± 0.003 | 0.092 ± 0.001 | 0.353 ± 0.002 |
| 3-feature (platform schema) | HistGradientBoosting | 3 | 0.614 ± 0.001 | 0.794 ± 0.005 | 0.693 ± 0.003 | 0.623 ± 0.003 | 0.907 ± 0.001 | 0.109 ± 0.000 | 0.386 ± 0.001 |
| 3-feature (platform schema) | LogisticRegression | 3 | 0.236 ± 0.001 | 0.603 ± 0.003 | 0.339 ± 0.001 | 0.136 ± 0.001 | 0.641 ± 0.002 | 0.427 ± 0.003 | 0.764 ± 0.001 |
| 3-feature (platform schema) | XGBoost | 3 | 0.614 ± 0.002 | 0.794 ± 0.007 | 0.693 ± 0.003 | 0.623 ± 0.004 | 0.908 ± 0.001 | 0.109 ± 0.001 | 0.386 ± 0.002 |
| 7-feature (original) | RandomForest | 3 | 0.663 ± 0.001 | 0.972 ± 0.003 | 0.788 ± 0.001 | 0.753 ± 0.001 | 0.954 ± 0.001 | 0.108 ± 0.001 | 0.337 ± 0.001 |
| 7-feature (original) | HistGradientBoosting | 3 | 0.647 ± 0.001 | 0.984 ± 0.004 | 0.781 ± 0.001 | 0.747 ± 0.002 | 0.952 ± 0.000 | 0.117 ± 0.001 | 0.353 ± 0.001 |
| 7-feature (original) | LogisticRegression | 3 | 0.679 ± 0.002 | 0.872 ± 0.007 | 0.763 ± 0.004 | 0.712 ± 0.005 | 0.944 ± 0.002 | 0.090 ± 0.000 | 0.321 ± 0.002 |
| 7-feature (original) | XGBoost | 3 | 0.650 ± 0.002 | 0.982 ± 0.004 | 0.782 ± 0.001 | 0.748 ± 0.002 | 0.952 ± 0.000 | 0.116 ± 0.001 | 0.350 ± 0.002 |

### B. leave-one-station-out

| Features | Model | Folds | Precision | Recall | F1 | MCC | ROC-AUC | FPR | FDR |
|---|---|---|---|---|---|---|---|---|---|
| 3-feature (platform schema) | RandomForest | 3 | 0.687 ± 0.018 | 0.621 ± 0.504 | 0.548 ± 0.410 | 0.548 ± 0.409 | 0.820 ± 0.288 | 0.015 ± 0.002 | 0.313 ± 0.018 |
| 3-feature (platform schema) | HistGradientBoosting | 3 | 0.582 ± 0.094 | 0.650 ± 0.492 | 0.499 ± 0.306 | 0.496 ± 0.334 | 0.790 ± 0.340 | 0.031 ± 0.002 | 0.418 ± 0.094 |
| 3-feature (platform schema) | LogisticRegression | 3 | 0.178 ± 0.308 | 0.043 ± 0.074 | 0.069 ± 0.120 | -0.057 ± 0.097 | 0.155 ± 0.172 | 0.207 ± 0.098 | 0.822 ± 0.308 |
| 3-feature (platform schema) | XGBoost | 3 | 0.599 ± 0.145 | 0.649 ± 0.500 | 0.488 ± 0.308 | 0.498 ± 0.317 | 0.793 ± 0.332 | 0.028 ± 0.008 | 0.401 ± 0.145 |
| 7-feature (original) | RandomForest | 3 | 0.766 ± 0.056 | 0.615 ± 0.470 | 0.591 ± 0.391 | 0.588 ± 0.391 | 0.916 ± 0.140 | 0.014 ± 0.007 | 0.234 ± 0.056 |
| 7-feature (original) | HistGradientBoosting | 3 | 0.681 ± 0.038 | 0.755 ± 0.307 | 0.697 ± 0.172 | 0.612 ± 0.321 | 0.899 ± 0.169 | 0.072 ± 0.099 | 0.319 ± 0.038 |
| 7-feature (original) | LogisticRegression | 3 | 0.870 ± 0.201 | 0.710 ± 0.085 | 0.780 ± 0.134 | 0.682 ± 0.310 | 0.889 ± 0.181 | 0.097 ± 0.168 | 0.130 ± 0.201 |
| 7-feature (original) | XGBoost | 3 | 0.711 ± 0.040 | 0.653 ± 0.463 | 0.604 ± 0.342 | 0.582 ± 0.379 | 0.903 ± 0.163 | 0.024 ± 0.018 | 0.289 ± 0.040 |

### C. chronological 80/20

| Features | Model | Folds | Precision | Recall | F1 | MCC | ROC-AUC | FPR | FDR |
|---|---|---|---|---|---|---|---|---|---|
| 3-feature (platform schema) | RandomForest | 1 | 0.615 ± 0.000 | 0.740 ± 0.000 | 0.671 ± 0.000 | 0.565 ± 0.000 | 0.841 ± 0.000 | 0.139 ± 0.000 | 0.385 ± 0.000 |
| 3-feature (platform schema) | HistGradientBoosting | 1 | 0.599 ± 0.000 | 0.755 ± 0.000 | 0.668 ± 0.000 | 0.561 ± 0.000 | 0.845 ± 0.000 | 0.151 ± 0.000 | 0.401 ± 0.000 |
| 3-feature (platform schema) | LogisticRegression | 1 | 0.407 ± 0.000 | 0.734 ± 0.000 | 0.524 ± 0.000 | 0.354 ± 0.000 | 0.768 ± 0.000 | 0.319 ± 0.000 | 0.593 ± 0.000 |
| 3-feature (platform schema) | XGBoost | 1 | 0.598 ± 0.000 | 0.759 ± 0.000 | 0.669 ± 0.000 | 0.561 ± 0.000 | 0.846 ± 0.000 | 0.153 ± 0.000 | 0.402 ± 0.000 |
| 7-feature (original) | RandomForest | 1 | 0.622 ± 0.000 | 0.992 ± 0.000 | 0.765 ± 0.000 | 0.709 ± 0.000 | 0.911 ± 0.000 | 0.180 ± 0.000 | 0.378 ± 0.000 |
| 7-feature (original) | HistGradientBoosting | 1 | 0.623 ± 0.000 | 0.992 ± 0.000 | 0.765 ± 0.000 | 0.709 ± 0.000 | 0.910 ± 0.000 | 0.180 ± 0.000 | 0.377 ± 0.000 |
| 7-feature (original) | LogisticRegression | 1 | 0.626 ± 0.000 | 0.888 ± 0.000 | 0.734 ± 0.000 | 0.654 ± 0.000 | 0.905 ± 0.000 | 0.159 ± 0.000 | 0.374 ± 0.000 |
| 7-feature (original) | XGBoost | 1 | 0.624 ± 0.000 | 0.994 ± 0.000 | 0.766 ± 0.000 | 0.711 ± 0.000 | 0.910 ± 0.000 | 0.179 ± 0.000 | 0.376 ± 0.000 |

### Leave-one-station-out, per held-out pond (RandomForest)

| Features | Held-out | Prevalence (test) | Precision | Recall | F1 | FPR | FDR |
|---|---|---|---|---|---|---|---|
| 3-feature (platform schema) | held-out station1 | 3.7% | 0.670 | 0.931 | 0.779 | 0.018 | 0.330 |
| 3-feature (platform schema) | held-out station2 | 3.6% | 0.707 | 0.893 | 0.789 | 0.014 | 0.293 |
| 3-feature (platform schema) | held-out station3 | 45.6% | 0.685 | 0.039 | 0.075 | 0.015 | 0.315 |
| 7-feature (original) | held-out station1 | 3.7% | 0.710 | 0.943 | 0.810 | 0.015 | 0.290 |
| 7-feature (original) | held-out station2 | 3.6% | 0.821 | 0.826 | 0.823 | 0.007 | 0.179 |
| 7-feature (original) | held-out station3 | 45.6% | 0.766 | 0.076 | 0.139 | 0.020 | 0.234 |

## 4. FPR vs FDR — what the "35 % false positives" means

- **FPR** = FP / (FP + TN): share of *normal* readings that raise an alarm.
- **FDR** = FP / (FP + TP) = 1 − precision: share of *alarms* that are false.

In the original random-split result (precision 0.653) about 35 % of alarms were false (FDR), while the FPR was ~11 % (1397 / 12262). Report both and name them correctly. For a safety-critical alert (low DO kills fish) a high-recall / high-FDR operating point is defensible only if alarms are cheap to check; with a 5-15-minute sampling interval even an FPR of 10 % produces many false alarms per pond per day (alarm fatigue). The deterministic threshold alerts already in the platform (DO < 4 mg/L, T > 34 °C, pH 6.5-9.0) should remain the primary safety mechanism; the ML model can only be a secondary advisory signal.

## 5. Notes for the paper

- Present the 3-feature result as the platform-relevant one; the 7-feature result is a reference showing what the missing sensors would add.
- Use the leave-one-station-out and chronological numbers, not the random split, as the headline; show the random split only to explain why the earlier number was optimistic.
- The data are Indian ponds with an undocumented label; state that local (Bangladeshi) data and expert-defined labels are required before any deployment claim.
- Random seed: 42; models, hyper-parameters and the cleaning steps are in this script.
