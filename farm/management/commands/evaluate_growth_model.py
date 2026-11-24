"""
farm/management/commands/evaluate_growth_model.py
─────────────────────────────────────────────────────────────────────────────
Runs compare_models_for_paper() (farm/services/ml_prediction.py) and saves a
paper-ready report: Markdown + a booktabs LaTeX table (three-line table, as
required by the journal).

Reviewer points addressed (Major #2, Minor #3, #7, #8):
  * metrics for REAL data are reported separately from synthetic data
  * k, random seed and mean +/- std for every metric
  * exact synthetic-data specification
  * baseline (persistence) and a paired Wilcoxon p-value against it
  * if there is not enough real data the report says so explicitly and does
    NOT present synthetic numbers as real-world validation

USAGE
-----
    python manage.py evaluate_growth_model
"""
from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from farm.models import FishBatch, GrowthRecord
from farm.services.ml_prediction import compare_models_for_paper


def _pm(row, key, nd):
    """'mean ± std' string."""
    return f"{row[key]:.{nd}f} ± {row[key + '_std']:.{nd}f}"


def _fmt_p(p):
    if p is None:
        return "n/a"
    return "<0.001" if p < 0.001 else f"{p:.3f}"


class Command(BaseCommand):
    help = "Run compare_models_for_paper() and save a paper-ready ML growth model report (.md + .tex)."

    def add_arguments(self, parser):
        parser.add_argument("--out-dir", type=str, default=None)

    def handle(self, *args, **opts):
        out_dir = Path(opts["out_dir"]) if opts["out_dir"] else (
            Path(settings.BASE_DIR) / "research" / "growth_model_eval" / "results"
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        ts = timezone.now().strftime("%Y%m%d_%H%M%S")

        n_batches = FishBatch.objects.count()
        n_growth = GrowthRecord.objects.count()

        self.stdout.write("[running] compare_models_for_paper() — trains every model under "
                          "grouped cross-validation, may take a moment...")
        result = compare_models_for_paper()

        md_path = out_dir / f"growth_model_report_{ts}.md"
        tex_path = out_dir / f"growth_model_table_{ts}.tex"
        json_path = out_dir / f"growth_model_results_{ts}.json"

        self._write_report(md_path, result, n_batches, n_growth)
        self._write_latex(tex_path, result)
        json_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")

        for p in (md_path, tex_path, json_path):
            self.stdout.write(self.style.SUCCESS(f"[saved] {p}"))
        re_ = result["real_eval"]
        if not re_["available"]:
            self.stdout.write(self.style.WARNING(f"[real data] NOT available: {re_['reason']}"))

    # ── Markdown ───────────────────────────────────────────────────────────
    def _write_report(self, path, result, n_batches, n_growth):
        info, spec, re_ = result["dataset_info"], result["synthetic_spec"], result["real_eval"]
        with open(path, "w", encoding="utf-8") as f:
            f.write("# ML Growth Prediction Model — Evaluation Report\n\n")
            f.write(f"**Run date:** {timezone.now().strftime('%Y-%m-%d %H:%M')}\n\n")

            f.write("## 1. Experimental setup (for reproducibility)\n\n")
            f.write("| Item | Value |\n|---|---|\n")
            f.write(f"| Target | average fish weight {info['prediction_window_days']} days ahead (g); "
                    f"models learn the gain, metrics are on weight |\n")
            f.write(f"| Features ({info['features']}) | {', '.join(info['feature_names'])} |\n")
            f.write(f"| Random seed | {info['random_seed']} |\n")
            f.write(f"| Cross-validation | k = {info['cv_folds']} (KFold, shuffled) on synthetic data; "
                    f"GroupKFold by batch on real data |\n")
            f.write(f"| Real rows / batches in DB | {info['real_samples']} / {info['real_batches']} "
                    f"({n_growth} GrowthRecords, {n_batches} FishBatches) |\n")
            f.write(f"| Real rows used in training | {'yes' if info['real_used_in_training'] else 'NO'} |\n")
            f.write(f"| Synthetic rows | {info['synthetic_samples']} |\n")
            f.write(f"| Real-row sample weight | {info['real_sample_weight']} (rows are NOT duplicated) |\n")
            f.write(f"| Max gap between records | {info['max_gap_days']} days (gains rescaled linearly to the "
                    f"{info['prediction_window_days']}-day horizon) |\n\n")

            f.write("## 2. Data-source disclosure\n\n")
            if re_["available"]:
                f.write(f"Real data: {re_['n_rows']} rows from {re_['n_batches']} batches. "
                        f"Section 4 reports real-data metrics; Section 3 is synthetic only.\n\n")
            else:
                f.write(f"⚠️ **{re_['reason']}**\n\n"
                        "State this in Methodology and Limitations. Section 3 must be described as a "
                        "proof-of-concept on synthetic data, not as validation.\n\n")

            f.write("## 3. Synthetic data — k-fold cross-validation (mean ± std over folds)\n\n")
            f.write("| Model | R² | MAE (g) | RMSE (g) | Wilcoxon p vs. persistence |\n|---|---|---|---|---|\n")
            for r in result["synthetic_cv"]["models"]:
                f.write(f"| {r['name']} | {_pm(r, 'r2', 4)} | {_pm(r, 'mae', 2)} | {_pm(r, 'rmse', 2)} | "
                        f"{_fmt_p(r.get('p_vs_persistence')) if r['n_folds'] else '—'} |\n")
            f.write(f"\nBest by MAE: **{result['best_model']}**. ")
            f.write("R² close to 1 is expected here by construction: the targets are a deterministic function "
                    "of species, age, temperature and DO plus ±15 % noise, and current weight together with "
                    "age identifies the growth rate. It shows that the learners recover the generator — "
                    "**not** real-world skill.\n\n")

            f.write("## 4. Real data\n\n")
            if not re_["available"]:
                f.write("*Not available — see Section 2.*\n\n")
            else:
                pb = re_["persistence_baseline_real"]
                f.write(f"Persistence baseline on real rows: R² = {pb['r2']:.4f}, MAE = {pb['mae']:.2f} g, "
                        f"RMSE = {pb['rmse']:.2f} g.\n\n")
                f.write("### 4a. Trained on synthetic only → tested on all real rows\n\n")
                f.write("| Model | R² | MAE (g) | RMSE (g) |\n|---|---|---|---|\n")
                for r in re_["real_transfer"]:
                    f.write(f"| {r['name']} | {r['r2']:.4f} | {r['mae']:.2f} | {r['rmse']:.2f} |\n")
                for title, key in (("4b. Grouped CV (synthetic + real-train batches → held-out real batches)",
                                    "real_grouped_cv"),
                                   ("4c. Grouped CV, real data only (no synthetic rows)", "real_only_cv")):
                    f.write(f"\n### {title} — k = {re_['k_folds']}\n\n")
                    f.write("| Model | R² | MAE (g) | RMSE (g) | Wilcoxon p vs. persistence |\n|---|---|---|---|---|\n")
                    for r in re_[key]:
                        f.write(f"| {r['name']} | {_pm(r, 'r2', 4)} | {_pm(r, 'mae', 2)} | {_pm(r, 'rmse', 2)} | "
                                f"{_fmt_p(r.get('p_vs_persistence'))} |\n")
                f.write("\nRows of one batch are not independent, so the pooled Wilcoxon p-values are "
                        "optimistic; rely on the grouped-CV mean ± std.\n")

            f.write("\n## 5. Synthetic data specification\n\n```json\n")
            f.write(json.dumps(spec, indent=2, ensure_ascii=False))
            f.write("\n```\n\n")

            f.write("## 6. Notes for the paper\n\n")
            f.write("- Cite the persistence baseline in every results table; a model that does not beat it "
                    "has no value.\n")
            f.write("- No comparison with Costa et al. / Chen et al. is possible without their data or code; "
                    "say so explicitly, or re-implement their method and run it on the same rows.\n")
            f.write("- Re-run this command as real GrowthRecords accumulate (needs >= 10 rows from >= 2 batches).\n")

    # ── LaTeX (booktabs three-line table) ──────────────────────────────────
    def _write_latex(self, path, result):
        re_ = result["real_eval"]
        rows = re_["real_grouped_cv"] if re_["available"] else result["synthetic_cv"]["models"]
        cap = ("Growth-prediction performance on real held-out batches (grouped CV)."
               if re_["available"] else
               "Growth-prediction performance on \\emph{synthetic} data only (no real validation).")
        k = re_["k_folds"] if re_["available"] else result["synthetic_cv"]["k_folds"]
        lines = [
            "% requires \\usepackage{booktabs}",
            "\\begin{table}[htbp]", "\\centering",
            f"\\caption{{{cap} Mean $\\pm$ std over {k} folds; seed {result['dataset_info']['random_seed']}.}}",
            "\\label{tab:growth}",
            "\\begin{tabular}{lccc}", "\\toprule",
            "Model & $R^2$ & MAE (g) & RMSE (g) \\\\", "\\midrule",
        ]
        for r in rows:
            if r["n_folds"] == 0:   # baseline row (no folds)
                lines.append(f"{r['name']} & {r['r2']:.4f} & {r['mae']:.2f} & {r['rmse']:.2f} \\\\")
            else:
                lines.append(f"{r['name']} & ${r['r2']:.4f}\\pm{r['r2_std']:.4f}$ & "
                             f"${r['mae']:.2f}\\pm{r['mae_std']:.2f}$ & ${r['rmse']:.2f}\\pm{r['rmse_std']:.2f}$ \\\\")
        if re_["available"]:
            pb = re_["persistence_baseline_real"]
            lines.append(f"Persistence (baseline) & {pb['r2']:.4f} & {pb['mae']:.2f} & {pb['rmse']:.2f} \\\\")
        lines += ["\\bottomrule", "\\end{tabular}", "\\end{table}", ""]
        path.write_text("\n".join(lines), encoding="utf-8")
