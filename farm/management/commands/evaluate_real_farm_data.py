"""
python manage.py evaluate_real_farm_data [--tag farmA] [--skip-ml]

Report + booktabs table for imported REAL batches: FCR, survival, SGR, and the
feed-model comparison (amounts only). With no imported data it says so and
writes no numbers. The ML real-data section calls compare_models_for_paper(),
which uses ALL growth records in the database — for a clean result, run it on a
database that contains only the real farm data.
"""
from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from farm.services import real_data_eval as rd


def _f(x, nd=2):
    return "n/a" if x is None else f"{x:.{nd}f}"


class Command(BaseCommand):
    help = "Evaluate imported real farm batches (FCR, survival, feed model comparison, ML real-data)."

    def add_arguments(self, p):
        p.add_argument("--tag")
        p.add_argument("--out-dir")
        p.add_argument("--skip-ml", action="store_true")

    def handle(self, *a, **o):
        out = Path(o["out_dir"]) if o["out_dir"] else Path(settings.BASE_DIR) / "research" / "real_farm_eval" / "results"
        out.mkdir(parents=True, exist_ok=True)
        ts = timezone.now().strftime("%Y%m%d_%H%M%S")
        batches = rd.tagged_batches(o["tag"])
        md = out / f"real_farm_report_{ts}.md"
        if not batches:
            md.write_text("# Real farm data evaluation\n\n**No imported real data found** "
                          "(batches tagged `[IMPORT:...]`). No numbers are reported. "
                          "Import data with `import_farm_data` first.\n", encoding="utf-8")
            self.stdout.write(self.style.WARNING(f"No imported real data. [saved] {md}"))
            return
        stats = [rd.batch_stats(b) for b in batches]
        summ = rd.summarise(stats)
        ml = None
        if not o["skip_ml"]:
            from farm.services.ml_prediction import compare_models_for_paper
            ml = compare_models_for_paper()["real_eval"]

        L = ["# Real farm data evaluation\n", f"Run: {timezone.now():%Y-%m-%d %H:%M}\n",
             f"Batches: {summ['n_batches']} (usable {summ['n_usable']}, with FCR {summ['n_fcr']})\n"]
        if summ["n_fcr"] < 3:
            L.append("⚠️ **Fewer than 3 batches with FCR: report these as case descriptions, "
                     "not as statistics or generalisable results.**\n")
        L += ["## 1. Per batch\n",
              "| Batch | Species | Days | Survival | SGR (%/d) | Gain (kg) | Feed (kg) | FCR | Benchmark FCR |",
              "|---|---|---|---|---|---|---|---|---|"]
        for s in stats:
            if not s["usable"]:
                L.append(f"| {s['ref']} | {s['species']} | — | {s['reason']} | | | | | |")
                continue
            lo, hi = s["fcr_benchmark"]
            L.append(f"| {s['ref']} | {s['species']} | {s['days']} | {100 * s['survival']:.1f}% | "
                     f"{_f(s['sgr_pct_day'])} | {s['gain_kg']:.1f} | {s['feed_kg']:.1f} | {_f(s['fcr'])} | {lo}–{hi} |")
        if summ["n_fcr"]:
            L.append(f"\nFCR: mean {summ['fcr_mean']:.2f}"
                     + (f" ± {summ['fcr_sd']:.2f}" if summ.get("fcr_sd") is not None else "")
                     + f", median {summ['fcr_median']:.2f}, range {summ['fcr_min']:.2f}–{summ['fcr_max']:.2f}.")
        L.append("\nFCR = feed given up to the last weighing / (final biomass − stocking biomass). "
                 "Dead-fish biomass is not added back (this makes FCR slightly optimistic when mortality is high). "
                 "Survival is from the last weighing's surviving_count.\n")
        bad = [s for s in stats if s.get("usable") and s["mortality_logged"] and
               abs(s["mortality_logged"] - s["mortality_from_counts"]) > 0.1 * max(s["mortality_from_counts"], 1)]
        for s in bad:
            L.append(f"- ⚠️ {s['ref']}: logged mortality {s['mortality_logged']} vs {s['mortality_from_counts']} "
                     f"implied by counts — records disagree.")
        L += ["\n## 2. Feed model vs. actual feeding (amounts only)\n",
              "| Batch | Feed days | Days compared | Actual (kg) | Model (kg) | Actual / model |", "|---|---|---|---|---|---|"]
        for s in stats:
            if s.get("usable"):
                fm = s["feed_model"]
                L.append(f"| {s['ref']} | {fm['feed_days']} | {fm['days_compared']} ({100 * fm['coverage']:.0f}%) | "
                         f"{fm['actual_kg']:.1f} | {fm['recommended_kg']:.1f} | {_f(fm['ratio_actual_to_recommended'])} |")
        L.append("\nOnly days with a water-temperature record (≤ 1 day old) are compared; the water value is used "
                 "for both the profile rate and the temperature factor. **This is not an accuracy score**: the "
                 "farmer's feeding is not ground truth, and the FCR the model's amounts would have produced is unknown.\n")
        L.append("## 3. ML growth model on real rows\n")
        if ml is None:
            L.append("Skipped (`--skip-ml`).\n")
        elif not ml["available"]:
            L.append(f"Not available: {ml['reason']}\n")
        else:
            L.append(f"{ml['n_rows']} rows from {ml['n_batches']} batches; see `evaluate_growth_model` for the full "
                     f"tables (this section only confirms the data suffices).\n")
        md.write_text("\n".join(L), encoding="utf-8")

        tex = ["% requires \\usepackage{booktabs}", "\\begin{table}[htbp]", "\\centering",
               "\\caption{Production outcomes of the real farm batches.}", "\\label{tab:realfarm}",
               "\\begin{tabular}{lcccccc}", "\\toprule",
               "Batch & Days & Survival (\\%) & SGR (\\%/d) & Gain (kg) & Feed (kg) & FCR \\\\", "\\midrule"]
        for s in stats:
            if s.get("usable"):
                tex.append(f"{s['ref']} & {s['days']} & {100 * s['survival']:.1f} & {_f(s['sgr_pct_day'])} & "
                           f"{s['gain_kg']:.1f} & {s['feed_kg']:.1f} & {_f(s['fcr'])} \\\\")
        tex += ["\\bottomrule", "\\end{tabular}", "\\end{table}", ""]
        (out / f"real_farm_table_{ts}.tex").write_text("\n".join(tex).replace("_", "\\_"), encoding="utf-8")
        (out / f"real_farm_results_{ts}.json").write_text(
            json.dumps({"summary": summ, "batches": stats, "ml_real_eval": ml}, indent=2, default=str), encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"[saved] {md}"))
