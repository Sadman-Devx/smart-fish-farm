"""
train_water_quality_station_split.py
=========================================================
Independent research experiment (NOT a production component of AquaSmart).

Why this script exists (peer-review revision, Major #3 / Minor #8)
------------------------------------------------------------------
The original experiment (train_water_quality_full.py) had three problems:

1. It used 7 features (nitrate, ammonia, turbidity, manganese, ...) although the
   AquaSmart platform sensor schema only provides THREE: water temperature,
   dissolved oxygen and pH. Its result says nothing about what the platform
   could do with its own sensors.
2. It used a random 80/20 split over a 20-minute time series from only 3 ponds.
   Neighbouring readings are almost identical, so train and test are not
   independent, and the three ponds have very different label prevalence
   (see the station table in the report), so a random split is optimistic.
3. It reported accuracy/F1 only; the false-positive RATE and the false
   discovery rate (share of alarms that are false) were never reported.

This script therefore evaluates, for BOTH the 3-feature (platform schema) and
the 7-feature (original) sets:

  A. random stratified 80/20 split      (reproduces the old protocol; repeated)
  B. leave-one-station-out (LOSO)       (generalisation to an unseen pond)
  C. chronological split (first 80 % of time -> last 20 %)

with accuracy, balanced accuracy, precision, recall, F1, MCC, ROC-AUC,
FPR (false-positive rate = FP/(FP+TN)) and FDR (false-discovery rate =
FP/(FP+TP) = 1 - precision). Mean +/- std over folds/repeats is reported.

Data: Kaggle `pondsdata` (apgopi), 3 fishponds in Guntur, Andhra Pradesh, India,
Feb 2022 - Jan 2023. The origin of its `label` column is not documented; a
shallow decision tree reproduces it almost entirely from manganese and nitrate
(see report), i.e. it behaves like a threshold rule on variables the platform
does not measure. Results must therefore be presented as a feasibility
demonstration of the ML pipeline, not as validated water-quality prediction for
Bangladesh.

USAGE
-----
    python train_water_quality_station_split.py
    python train_water_quality_station_split.py --quick      # smoke test, fewer trees
"""
from __future__ import annotations

import argparse
import json
import math
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

SEED = 42
HERE = Path(__file__).resolve().parent

TARGET = "label"
FEATURES_7 = ["NITRATE(PPM)", "PH", "AMMONIA(mg/l)", "TEMP", "DO", "TURBIDITY", "MANGANESE(mg/l)"]
FEATURES_3 = ["TEMP", "DO", "PH"]          # = AquaSmart sensor schema
FEATURE_SETS = {"3-feature (platform schema)": FEATURES_3, "7-feature (original)": FEATURES_7}


# ── Data ──────────────────────────────────────────────────────────────────────

def load_clean(path: Path):
    df = pd.read_csv(path, low_memory=False)
    n_raw = len(df)
    df["station"] = df["station"].astype(str).str.strip().str.lower()
    for c in FEATURES_7 + [TARGET]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["ts"] = pd.to_datetime(df["Date"].astype(str) + " " + df["Time"].astype(str),
                              dayfirst=True, errors="coerce")

    log = {"raw_rows": n_raw}
    df = df.dropna(subset=FEATURES_7 + [TARGET, "ts"])
    log["after_dropna_and_timestamp_parse"] = len(df)
    df = df.drop_duplicates(subset=FEATURES_7 + [TARGET, "station", "ts"])
    log["after_dedup"] = len(df)
    # Same physical-plausibility filter as the original script (kept for comparability).
    df = df[(df["TEMP"] > 5) & (df["DO"] >= 0) & (df["PH"] > 0) &
            (df["NITRATE(PPM)"] >= 0) & (df["TURBIDITY"] >= 0)]
    log["after_sanity_filter"] = len(df)
    log["remaining_implausible"] = {
        "DO > 20 mg/L": int((df["DO"] > 20).sum()),
        "TEMP > 40 C": int((df["TEMP"] > 40).sum()),
        "max DO": float(df["DO"].max()), "max TEMP": float(df["TEMP"].max()),
    }
    df = df.sort_values("ts").reset_index(drop=True)
    df[TARGET] = df[TARGET].astype(int)
    return df, log


def station_table(df: pd.DataFrame) -> list[dict]:
    g = df.groupby("station")[TARGET].agg(["count", "mean"])
    return [{"station": s, "rows": int(r["count"]), "risky_share": round(float(r["mean"]), 4)}
            for s, r in g.iterrows()]


def label_rule_probe(df: pd.DataFrame) -> dict:
    """How well does a depth-3 tree explain the label from each feature set?"""
    from sklearn.tree import DecisionTreeClassifier, export_text
    out = {"majority_class_accuracy": round(1 - float(df[TARGET].mean()), 4)}
    for name, feats in FEATURE_SETS.items():
        t = DecisionTreeClassifier(max_depth=3, random_state=SEED).fit(df[feats], df[TARGET])
        out[name] = {"depth3_tree_accuracy": round(float(t.score(df[feats], df[TARGET])), 4)}
        if len(feats) == 7:
            out[name]["rules"] = export_text(t, feature_names=feats)
    return out


# ── Models ────────────────────────────────────────────────────────────────────

def make_models(y_train: np.ndarray, quick: bool):
    from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    n_pos, n_neg = int((y_train == 1).sum()), int((y_train == 0).sum())
    trees = 60 if quick else 250
    models = {
        "RandomForest": Pipeline([("sc", StandardScaler()), ("m", RandomForestClassifier(
            n_estimators=trees, max_depth=14, min_samples_split=4, min_samples_leaf=2,
            class_weight="balanced", random_state=SEED, n_jobs=-1))]),
        "HistGradientBoosting": Pipeline([("sc", StandardScaler()), ("m", HistGradientBoostingClassifier(
            max_iter=60 if quick else 200, learning_rate=0.08, max_depth=5,
            class_weight="balanced", random_state=SEED))]),
        "LogisticRegression": Pipeline([("sc", StandardScaler()), ("m", LogisticRegression(
            class_weight="balanced", max_iter=2000))]),
    }
    try:
        from xgboost import XGBClassifier
        models["XGBoost"] = Pipeline([("sc", StandardScaler()), ("m", XGBClassifier(
            n_estimators=trees, learning_rate=0.08, max_depth=5, subsample=0.85, colsample_bytree=0.85,
            scale_pos_weight=(n_neg / n_pos) if n_pos else 1.0, eval_metric="logloss",
            random_state=SEED, n_jobs=-1, verbosity=0))])
    except ImportError:
        pass
    return models


# ── Metrics ───────────────────────────────────────────────────────────────────

def compute_metrics(y, pred, proba) -> dict:
    from sklearn.metrics import (accuracy_score, balanced_accuracy_score, confusion_matrix,
                                 matthews_corrcoef, roc_auc_score)
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    div = lambda a, b: float(a / b) if b else float("nan")
    # sklearn convention (zero_division=0): precision/recall/F1 are 0 when undefined, so that
    # averages over folds always use the SAME folds for every metric. FDR is left NaN when the
    # model raised no alarm at all (the share of false alarms is then genuinely undefined).
    precision = float(tp / (tp + fp)) if (tp + fp) else 0.0
    recall = float(tp / (tp + fn)) if (tp + fn) else 0.0
    f1 = float(2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    try:
        auc = float(roc_auc_score(y, proba))
    except ValueError:                       # only one class in the test set
        auc = float("nan")
    return {
        "accuracy": float(accuracy_score(y, pred)),
        "balanced_accuracy": float(balanced_accuracy_score(y, pred)),
        "precision": precision, "recall": recall, "f1": f1,
        "mcc": float(matthews_corrcoef(y, pred)) if len(set(y)) > 1 or len(set(pred)) > 1 else 0.0,
        "roc_auc": auc,
        "fpr": div(fp, fp + tn),             # false-positive rate
        "fdr": div(fp, fp + tp),             # false-discovery rate = 1 - precision
        "tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp),
    }


def run_fold(scheme, fs_name, feats, fold_name, train, test, quick):
    rows = []
    ytr, yte = train[TARGET].values, test[TARGET].values
    for name, model in make_models(ytr, quick).items():
        model.fit(train[feats].values, ytr)
        proba = model.predict_proba(test[feats].values)[:, 1]
        pred = (proba >= 0.5).astype(int)
        rows.append({
            "scheme": scheme, "features": fs_name, "model": name, "fold": fold_name,
            "n_train": len(train), "n_test": len(test),
            "prevalence_train": float(ytr.mean()), "prevalence_test": float(yte.mean()),
            **compute_metrics(yte, pred, proba),
        })
    return rows


# ── Evaluation schemes ────────────────────────────────────────────────────────

def evaluate_all(df: pd.DataFrame, quick: bool, n_random: int):
    from sklearn.model_selection import train_test_split
    results = []
    stations = sorted(df["station"].unique())
    cut = df["ts"].quantile(0.8)

    for fs_name, feats in FEATURE_SETS.items():
        # A. random stratified split, repeated with different seeds
        for rep in range(n_random):
            tr, te = train_test_split(df, test_size=0.2, random_state=SEED + rep, stratify=df[TARGET])
            results += run_fold("A. random 80/20", fs_name, feats, f"seed {SEED + rep}", tr, te, quick)
        # B. leave-one-station-out
        for st in stations:
            results += run_fold("B. leave-one-station-out", fs_name, feats, f"held-out {st}",
                                df[df["station"] != st], df[df["station"] == st], quick)
        # C. chronological split
        results += run_fold("C. chronological 80/20", fs_name, feats, f"test from {cut:%Y-%m-%d}",
                            df[df["ts"] <= cut], df[df["ts"] > cut], quick)
    return results


METRIC_KEYS = ["accuracy", "balanced_accuracy", "precision", "recall", "f1", "mcc", "roc_auc", "fpr", "fdr"]


def summarise(results: list[dict]) -> list[dict]:
    res = pd.DataFrame(results)
    out = []
    for (scheme, fs, model), g in res.groupby(["scheme", "features", "model"], sort=False):
        row = {"scheme": scheme, "features": fs, "model": model, "n_folds": len(g)}
        for k in METRIC_KEYS:
            v = g[k].dropna()
            row[k] = float(v.mean()) if len(v) else float("nan")
            row[k + "_std"] = float(v.std(ddof=1)) if len(v) > 1 else 0.0
        out.append(row)
    return out


# ── Reports ───────────────────────────────────────────────────────────────────

def pm(row, k, nd=3):
    v, s = row[k], row[k + "_std"]
    return "n/a" if math.isnan(v) else f"{v:.{nd}f} ± {s:.{nd}f}"


def write_report(path: Path, log, stations, probe, results, summary, quick):
    sdf = pd.DataFrame(summary)
    with open(path, "w", encoding="utf-8") as f:
        f.write("# Water-quality risk classifier — station-aware evaluation\n\n")
        f.write("**Status: independent research experiment, not integrated into the AquaSmart platform.**\n\n")
        if quick:
            f.write("> ⚠️ Run with `--quick` (fewer trees) — smoke test only, do not quote these numbers.\n\n")

        f.write("## 1. Data and cleaning\n\n| Step | Rows |\n|---|---|\n")
        for k in ("raw_rows", "after_dropna_and_timestamp_parse", "after_dedup", "after_sanity_filter"):
            f.write(f"| {k} | {log[k]:,} |\n")
        f.write(f"\nImplausible values still present after the filter: {log['remaining_implausible']}.\n\n")
        f.write("| Station (pond) | Rows | Share labelled risky |\n|---|---|---|\n")
        for s in stations:
            f.write(f"| {s['station']} | {s['rows']:,} | {s['risky_share']:.1%} |\n")
        f.write("\nPond prevalence differs by more than 10x, so a random split that mixes ponds is "
                "not a test of generalisation.\n\n")

        f.write("## 2. How explainable is the label?\n\n")
        f.write(f"Majority-class accuracy: {probe['majority_class_accuracy']:.3f}.\n\n")
        for name in FEATURE_SETS:
            f.write(f"- {name}: depth-3 decision tree accuracy = {probe[name]['depth3_tree_accuracy']:.3f}\n")
        f.write("\nDepth-3 tree on the 7 features (the label is essentially a threshold rule on "
                "manganese/nitrate, which the platform does not measure):\n\n```\n"
                f"{probe['7-feature (original)']['rules']}```\n\n")

        f.write("## 3. Results (mean ± std over folds/repeats; decision threshold 0.5)\n\n")
        f.write("Convention: precision/recall/F1 are 0 when undefined (sklearn `zero_division=0`); FDR is "
                "omitted from the mean for folds where the model raised no alarm. LOSO means hide a very "
                "bimodal outcome — read the per-pond table below it.\n\n")
        for scheme in sorted(sdf["scheme"].unique()):
            f.write(f"### {scheme}\n\n")
            f.write("| Features | Model | Folds | Precision | Recall | F1 | MCC | ROC-AUC | FPR | FDR |\n"
                    "|---|---|---|---|---|---|---|---|---|---|\n")
            for _, r in sdf[sdf["scheme"] == scheme].iterrows():
                f.write(f"| {r['features']} | {r['model']} | {r['n_folds']} | {pm(r,'precision')} | {pm(r,'recall')} | "
                        f"{pm(r,'f1')} | {pm(r,'mcc')} | {pm(r,'roc_auc')} | {pm(r,'fpr')} | {pm(r,'fdr')} |\n")
            f.write("\n")

        f.write("### Leave-one-station-out, per held-out pond (RandomForest)\n\n")
        f.write("| Features | Held-out | Prevalence (test) | Precision | Recall | F1 | FPR | FDR |\n|---|---|---|---|---|---|---|---|\n")
        for r in results:
            if r["scheme"].startswith("B.") and r["model"] == "RandomForest":
                f.write(f"| {r['features']} | {r['fold']} | {r['prevalence_test']:.1%} | {r['precision']:.3f} | "
                        f"{r['recall']:.3f} | {r['f1']:.3f} | {r['fpr']:.3f} | {r['fdr']:.3f} |\n")

        f.write("\n## 4. FPR vs FDR — what the \"35 % false positives\" means\n\n"
                "- **FPR** = FP / (FP + TN): share of *normal* readings that raise an alarm.\n"
                "- **FDR** = FP / (FP + TP) = 1 − precision: share of *alarms* that are false.\n\n"
                "In the original random-split result (precision 0.653) about 35 % of alarms were false (FDR), "
                "while the FPR was ~11 % (1397 / 12262). Report both and name them correctly. For a "
                "safety-critical alert (low DO kills fish) a high-recall / high-FDR operating point is "
                "defensible only if alarms are cheap to check; with a 5-15-minute sampling interval even an "
                "FPR of 10 % produces many false alarms per pond per day (alarm fatigue). The deterministic "
                "threshold alerts already in the platform (DO < 4 mg/L, T > 34 °C, pH 6.5-9.0) should remain "
                "the primary safety mechanism; the ML model can only be a secondary advisory signal.\n\n")

        f.write("## 5. Notes for the paper\n\n"
                "- Present the 3-feature result as the platform-relevant one; the 7-feature result is a "
                "reference showing what the missing sensors would add.\n"
                "- Use the leave-one-station-out and chronological numbers, not the random split, as the "
                "headline; show the random split only to explain why the earlier number was optimistic.\n"
                "- The data are Indian ponds with an undocumented label; state that local (Bangladeshi) data "
                "and expert-defined labels are required before any deployment claim.\n"
                f"- Random seed: {SEED}; models, hyper-parameters and the cleaning steps are in this script.\n")


def write_latex(path: Path, summary):
    sdf = pd.DataFrame(summary)
    lines = ["% requires \\usepackage{booktabs}", "\\begin{table}[htbp]", "\\centering",
             "\\caption{Water-quality risk classifier on three ponds (3-feature platform schema). "
             "Mean $\\pm$ std; LOSO = leave-one-station-out. FPR: false-positive rate; "
             "FDR: false-discovery rate.}", "\\label{tab:wq}", "\\begin{tabular}{llcccc}", "\\toprule",
             "Protocol & Model & F1 & Recall & FPR & FDR \\\\", "\\midrule"]
    sub = sdf[sdf["features"].str.startswith("3-feature")]
    for scheme in sorted(sub["scheme"].unique()):
        short = scheme.split(". ", 1)[1].replace("leave-one-station-out", "LOSO")
        for _, r in sub[sub["scheme"] == scheme].iterrows():
            def c(k):
                return "n/a" if math.isnan(r[k]) else f"${r[k]:.3f}\\pm{r[k + '_std']:.3f}$"
            lines.append(f"{short} & {r['model']} & {c('f1')} & {c('recall')} & {c('fpr')} & {c('fdr')} \\\\")
        lines.append("\\midrule")
    lines[-1] = "\\bottomrule"
    lines += ["\\end{tabular}", "\\end{table}", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=str(HERE / "data" / "Ponds data.csv"))
    ap.add_argument("--out-dir", default=str(HERE / "results"))
    ap.add_argument("--quick", action="store_true", help="fewer trees; smoke test only")
    ap.add_argument("--random-repeats", type=int, default=3)
    args = ap.parse_args()

    out = Path(args.out_dir); out.mkdir(parents=True, exist_ok=True)
    df, log = load_clean(Path(args.data))
    print(f"[data] {log}")
    stations, probe = station_table(df), label_rule_probe(df)

    results = evaluate_all(df, args.quick, args.random_repeats)
    summary = summarise(results)

    tag = "water_quality_station_split" + ("_quick" if args.quick else "")
    write_report(out / f"{tag}_report.md", log, stations, probe, results, summary, args.quick)
    write_latex(out / f"{tag}_table.tex", summary)
    (out / f"{tag}_results.json").write_text(json.dumps(
        {"seed": SEED, "cleaning": log, "stations": stations, "label_probe": probe,
         "folds": results, "summary": summary}, indent=2, default=str), encoding="utf-8")
    print(f"[saved] {out / (tag + '_report.md')}")


if __name__ == "__main__":
    main()
