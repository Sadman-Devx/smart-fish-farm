"""
farm/services/disease_eval.py
─────────────────────────────────────────────────────────────────────────────
Pure (no Django / no network) statistics for the Fish Doctor evaluation, so the
numbers in the paper can be regenerated from the per-image CSV and unit-tested.

Reviewer point (Major #4): Wilson 95 % CI, confusion matrix, per-class
precision / recall / F1, failure analysis of the 0 % class, and Abstract
numbers generated from the data instead of typed by hand.

Row format (one dict per image):
    ground_truth : canonical label (disease_labels.CLASS_LABELS)
    predicted_label : canonical label or OTHER
    predicted_name : raw name given by the model (free-text mode) or label
    error : "" if the call succeeded
Rows with a non-empty `error` are excluded from every metric and counted
separately (they are not silently treated as wrong predictions).
"""
from __future__ import annotations

import math
from collections import Counter

from farm.services.disease_labels import CLASS_LABELS, LABELS, OTHER

Z95 = 1.959963984540054


def wilson_ci(successes: int, n: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion. (0, 0) if n == 0."""
    if n <= 0:
        return 0.0, 0.0
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def valid_rows(rows):
    return [r for r in rows if not r.get("error")]


def confusion_matrix(rows, labels=LABELS):
    """matrix[true][pred] counts; rows = true class, columns = predicted label."""
    m = {t: {p: 0 for p in labels} for t in labels}
    for r in valid_rows(rows):
        t, p = r["ground_truth"], r["predicted_label"]
        if t in m and p in m[t]:
            m[t][p] += 1
    return m


def _prf(tp, fp, fn):
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return prec, rec, f1


def per_class_metrics(rows, classes=CLASS_LABELS):
    """Per class: support, tp, fp, fn, precision, recall (+Wilson CI), F1."""
    cm = confusion_matrix(rows)
    out = []
    for c in classes:
        support = sum(cm[c].values())
        tp = cm[c][c]
        fn = support - tp
        fp = sum(cm[t][c] for t in LABELS if t != c)
        prec, rec, f1 = _prf(tp, fp, fn)
        lo, hi = wilson_ci(tp, support)
        out.append({"class": c, "support": support, "tp": tp, "fp": fp, "fn": fn,
                    "precision": prec, "recall": rec, "recall_ci_low": lo,
                    "recall_ci_high": hi, "f1": f1})
    return out


def cohens_kappa(rows, labels=LABELS):
    cm = confusion_matrix(rows, labels)
    n = sum(sum(r.values()) for r in cm.values())
    if n == 0:
        return 0.0
    po = sum(cm[l][l] for l in labels) / n
    pe = sum(sum(cm[l].values()) * sum(cm[t][l] for t in labels) for l in labels) / (n * n)
    return (po - pe) / (1 - pe) if pe < 1 else 0.0


def overall_metrics(rows):
    vr = valid_rows(rows)
    n = len(vr)
    correct = sum(1 for r in vr if r["ground_truth"] == r["predicted_label"])
    lo, hi = wilson_ci(correct, n)
    pcm = per_class_metrics(rows)
    present = [m for m in pcm if m["support"] > 0]
    macro_f1 = sum(m["f1"] for m in present) / len(present) if present else 0.0
    macro_rec = sum(m["recall"] for m in present) / len(present) if present else 0.0
    return {
        "n_total_rows": len(rows), "n_valid": n, "n_errors": len(rows) - n,
        "correct": correct, "accuracy": correct / n if n else 0.0,
        "accuracy_ci_low": lo, "accuracy_ci_high": hi,
        "macro_f1": macro_f1, "macro_recall": macro_rec,
        "kappa": cohens_kappa(rows),
        "other_rate": sum(1 for r in vr if r["predicted_label"] == OTHER) / n if n else 0.0,
    }


def distinct_names(rows) -> dict:
    """
    How many different raw disease-name strings the model produced, versus how
    many canonical labels they collapse to. (Explains the earlier "26 vs 105"
    / "12.5 distinct names" inconsistency: it must be counted on one denominator.)
    """
    vr = valid_rows(rows)
    names = {r["predicted_name"].strip().lower() for r in vr if r.get("predicted_name")}
    labels = {r["predicted_label"] for r in vr}
    return {"n_images": len(vr), "distinct_name_strings": len(names),
            "distinct_labels": len(labels)}


def failure_analysis(rows, top=3):
    """For every class: recall and the labels it was most often confused with."""
    cm = confusion_matrix(rows)
    out = []
    for c in CLASS_LABELS:
        support = sum(cm[c].values())
        wrong = Counter({p: k for p, k in cm[c].items() if p != c and k})
        out.append({"class": c, "support": support, "correct": cm[c][c],
                    "recall": cm[c][c] / support if support else 0.0,
                    "confused_with": wrong.most_common(top)})
    return sorted(out, key=lambda d: (d["support"] == 0, d["recall"]))


def class_balance(rows):
    return dict(Counter(r["ground_truth"] for r in valid_rows(rows)))


def meets_sample_requirement(rows, per_class=50, classes=CLASS_LABELS):
    bal = class_balance(rows)
    short = {c: bal.get(c, 0) for c in classes if bal.get(c, 0) < per_class}
    return (not short), short


def abstract_snippet(rows, label="constrained") -> str:
    """Sentence for the Abstract, built only from the data in `rows`."""
    o = overall_metrics(rows)
    if o["n_valid"] == 0:
        return "No valid evaluations."
    fa = failure_analysis(rows)
    worst = fa[0]
    return (f"On {o['n_valid']} labelled images ({len(class_balance(rows))} classes, "
            f"{label} output), the Fish Doctor agent reached an accuracy of "
            f"{o['accuracy']:.1%} (95% Wilson CI {o['accuracy_ci_low']:.1%}-"
            f"{o['accuracy_ci_high']:.1%}) and a macro-F1 of {o['macro_f1']:.2f}; "
            f"the weakest class was {worst['class']} (recall {worst['recall']:.1%}, "
            f"n = {worst['support']}).")
