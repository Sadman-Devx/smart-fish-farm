"""
train_water_quality_full.py
=========================================================
Research model — Water Quality Risk Classifier (FULL feature set).

Data source: Kaggle "pondsdata" (apgopi) — IoT sensor readings from
3 real fishponds (Guntur, Andhra Pradesh, India), Feb 2022 - Jan 2023,
~74.7k cleaned records.

Features:
    Nitrate (PPM), PH, Ammonia (mg/l), Temperature (C),
    Dissolved Oxygen (mg/l), Turbidity, Manganese (mg/l)
Target: label (0 = normal, 1 = risky water quality)
"""
import warnings
warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd
import joblib

from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.model_selection import cross_val_score, StratifiedKFold, train_test_split
from sklearn.metrics import (
    classification_report, f1_score, confusion_matrix,
    roc_auc_score, accuracy_score, precision_score, recall_score,
)

try:
    from xgboost import XGBClassifier
    HAS_XGBOOST = True
except ImportError:
    HAS_XGBOOST = False

RAW_PATH = "data/Ponds data.csv"
OUT_MODEL_PATH = "water_quality_risk_model_full.pkl"
OUT_REPORT_PATH = "water_quality_model_report.md"

FEATURES = ["NITRATE(PPM)", "PH", "AMMONIA(mg/l)", "TEMP", "DO", "TURBIDITY", "MANGANESE(mg/l)"]
TARGET = "label"

# ── 1. Load & clean ─────────────────────────────────────────────────────────
df = pd.read_csv(RAW_PATH, low_memory=False)
df = df[FEATURES + [TARGET]].copy()
for c in FEATURES + [TARGET]:
    df[c] = pd.to_numeric(df[c], errors="coerce")

n_raw = len(df)
df = df.dropna().drop_duplicates()
n_after_na = len(df)

# Sensor sanity filter (remove impossible dropout readings)
df = df[(df["TEMP"] > 5) & (df["DO"] >= 0) & (df["PH"] > 0) &
        (df["NITRATE(PPM)"] >= 0) & (df["TURBIDITY"] >= 0)]
n_final = len(df)

print(f"[data] raw={n_raw}  after_clean={n_after_na}  after_sanity_filter={n_final}")
print(df[TARGET].value_counts())

X = df[FEATURES].values
y = df[TARGET].values.astype(int)

# Stratified Train-Test Split (80/20)
X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, random_state=42, stratify=y
)

# Class weight calculation for Gradient Boosting / Imbalanced data
n_pos = int((y_train == 1).sum())
n_neg = int((y_train == 0).sum())
sample_weights_train = np.where(y_train == 1, n_neg / n_pos, 1.0)
scale_pos_weight = (n_neg / n_pos) if n_pos > 0 else 1.0

# ── 2. Candidate models ──────────────────────────────────────────────────────
candidates = {
    "RandomForest": Pipeline([
        ("scaler", StandardScaler()),
        ("model", RandomForestClassifier(
            n_estimators=250, max_depth=14, min_samples_split=4,
            min_samples_leaf=2, class_weight="balanced",
            random_state=42, n_jobs=-1)),
    ]),
    "GradientBoosting": Pipeline([
        ("scaler", StandardScaler()),
        ("model", GradientBoostingClassifier(
            n_estimators=200, learning_rate=0.08, max_depth=5,
            subsample=0.85, random_state=42)),
    ]),
    "LogisticRegression": Pipeline([
        ("scaler", StandardScaler()),
        ("model", LogisticRegression(class_weight="balanced", max_iter=2000)),
    ]),
}

if HAS_XGBOOST:
    candidates["XGBoost"] = Pipeline([
        ("scaler", StandardScaler()),
        ("model", XGBClassifier(
            n_estimators=250, learning_rate=0.08, max_depth=5,
            subsample=0.85, colsample_bytree=0.85,
            scale_pos_weight=scale_pos_weight,
            eval_metric="logloss", random_state=42, n_jobs=-1, verbosity=0)),
    ])
else:
    print("[warn] xgboost not installed — skipping XGBoost candidate")

best_model, best_name, best_f1 = None, "", -1.0
cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
cv_results = []

print("\n[cross-validation: F1 score, 5-fold, on training split]")
for name, pipe in candidates.items():
    # Fix: Handling sample weight for models that don't support class_weight parameter directly in CV
    if name == "GradientBoosting":
        scores = cross_val_score(
            pipe, X_train, y_train, cv=cv, scoring="f1", n_jobs=-1,
            params={'model__sample_weight': sample_weights_train}
        )
    else:
        scores = cross_val_score(pipe, X_train, y_train, cv=cv, scoring="f1", n_jobs=-1)
        
    mean_f1, std_f1 = float(np.mean(scores)), float(np.std(scores))
    cv_results.append((name, mean_f1, std_f1))
    print(f"  {name:20s} F1={mean_f1:.4f}  (+/- {std_f1:.4f})")
    if mean_f1 > best_f1:
        best_f1, best_name, best_model = mean_f1, name, pipe

# ── 3. Evaluate ALL candidates on held-out test set ─────────────────────────
print("\n[full test set evaluation for all models]")
all_test_metrics = {}

for name, pipe in candidates.items():
    if name == "GradientBoosting":
        pipe.fit(X_train, y_train, model__sample_weight=sample_weights_train)
    else:
        pipe.fit(X_train, y_train)
        
    y_pred = pipe.predict(X_test)
    y_proba = pipe.predict_proba(X_test)[:, 1]
    
    all_test_metrics[name] = {
        "accuracy": accuracy_score(y_test, y_pred),
        "precision": precision_score(y_test, y_pred),
        "recall": recall_score(y_test, y_pred),
        "f1": f1_score(y_test, y_pred),
        "roc_auc": roc_auc_score(y_test, y_proba),
    }

# Print comparison table in terminal
metrics_df = pd.DataFrame(all_test_metrics).T
print(metrics_df.round(4))

# Keep test_metrics for the best model to save in report/pkl
test_metrics = all_test_metrics[best_name]
y_pred_best = best_model.predict(X_test)
cm = confusion_matrix(y_test, y_pred_best)
report_text = classification_report(y_test, y_pred_best, target_names=["normal", "risky"])

# ── 4. Feature importance ────────────────────────────────────────────────────
importance = {}
inner = best_model.named_steps["model"]
if hasattr(inner, "feature_importances_"):
    importance = dict(sorted(
        zip(FEATURES, [round(float(v), 4) for v in inner.feature_importances_]),
        key=lambda kv: -kv[1]
    ))
    print("\n[feature importance, ranked]")
    for k, v in importance.items():
        print(f"  {k:18s} {v}")

# ── 5. Save Model Artifact (Trained strictly on Training Split to avoid Leakage) ─
joblib.dump({
    "model": best_model,
    "model_name": best_name,
    "features": FEATURES,
    "test_metrics": {k: round(v, 4) for k, v in test_metrics.items()},
    "cv_f1": round(best_f1, 4),
    "n_samples": n_final,
    "feature_importance": importance,
}, OUT_MODEL_PATH)
print(f"\n[saved model] {OUT_MODEL_PATH}")

# ── 6. Write markdown report ────────────────────────────────────────────────
with open(OUT_REPORT_PATH, "w") as f:
    f.write("# Water Quality Risk Classification — Model Report\n\n")
    f.write("**Dataset:** Kaggle `pondsdata` (apgopi) — IoT sensor data from 3 real "
            "aquaculture ponds, Guntur, Andhra Pradesh, India (Feb 2022 – Jan 2023).\n\n")
    f.write(f"- Raw records: {n_raw:,}\n")
    f.write(f"- After cleaning (missing/duplicate/invalid removal): {n_final:,}\n")
    f.write(f"- Class balance: {int((y==0).sum()):,} normal / {int((y==1).sum()):,} risky "
            f"({(y==1).mean()*100:.1f}% positive class)\n\n")

    f.write("## Features\n\n")
    f.write("| Feature | Description |\n|---|---|\n")
    descs = {
        "NITRATE(PPM)": "Nitrate concentration (parts per million)",
        "PH": "Water pH level",
        "AMMONIA(mg/l)": "Ammonia concentration (mg/L)",
        "TEMP": "Water temperature (°C)",
        "DO": "Dissolved oxygen (mg/L)",
        "TURBIDITY": "Water turbidity (clarity)",
        "MANGANESE(mg/l)": "Manganese concentration (mg/L)",
    }
    for feat in FEATURES:
        f.write(f"| {feat} | {descs[feat]} |\n")

    f.write("\n## Model Comparison (5-fold Stratified Cross-Validation, F1 score)\n\n")
    f.write("| Model | Mean F1 | Std Dev |\n|---|---|---|\n")
    for name, mean_f1, std_f1 in sorted(cv_results, key=lambda r: -r[1]):
        f.write(f"| {name} | {mean_f1:.4f} | ±{std_f1:.4f} |\n")

    f.write(f"\n**Best model:** {best_name}\n\n")

    f.write("## Held-out Test Set Performance (20% split, stratified)\n\n")
    f.write("| Metric | Score |\n|---|---|\n")
    for k, v in test_metrics.items():
        f.write(f"| {k.replace('_', ' ').title()} | {v:.4f} |\n")

    f.write("\n### Classification Report\n\n```\n")
    f.write(report_text)
    f.write("```\n\n")

    f.write("### Confusion Matrix\n\n")
    f.write("|  | Predicted Normal | Predicted Risky |\n|---|---|---|\n")
    f.write(f"| **Actual Normal** | {cm[0][0]} | {cm[0][1]} |\n")
    f.write(f"| **Actual Risky** | {cm[1][0]} | {cm[1][1]} |\n\n")

    if importance:
        f.write(f"## Feature Importance ({best_name})\n\n")
        f.write("| Feature | Importance |\n|---|---|\n")
        for k, v in importance.items():
            f.write(f"| {k} | {v} |\n")

    f.write("\n## Notes for the paper\n\n")
    f.write("- Class imbalance handled via `class_weight='balanced'` or `sample_weight`/`scale_pos_weight` "
            "to avoid synthetic-sample artifacts in a real-sensor dataset.\n")
    f.write("- Model selection used stratified 5-fold CV on the training split only; "
            "the held-out 20% test set was strictly preserved for final evaluation to prevent data leakage.\n")

print(f"[saved report] {OUT_REPORT_PATH}")