"""
farm/management/commands/export_method_tables.py
─────────────────────────────────────────────────────────────────────────────
Writes the "Methods" material the reviewers asked to see, straight from the
code so that paper and software cannot drift apart:

  feeding_profiles.tex / .md   FeedingProfile bands (booktabs, three-line table)
  feed_factors.tex             temperature and size factor tables
  feed_formula.tex             the feed equation (LaTeX)
  gemini_prompt_<lang>.txt     the exact Fish Doctor system prompt
  METHODS_EXPORT.md            index, parameter provenance, terminology

USAGE
    python manage.py export_method_tables [--out-dir DIR] [--from-db]

--from-db exports the profiles currently stored in the database instead of
the shipped defaults (use it if a farm edited them).
"""
from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from farm.ai_agent_views import DISEASE_FORMAT, build_system_prompt
from farm.models import FeedingProfile
from farm.services.feed_calculator import (
    DEFAULT_FEEDING_PROFILES,
    DEFAULT_FEED_RATE_PCT,
    DEFAULT_TEMP_C,
    PARAMETER_PROVENANCE,
    SIZE_FACTORS,
    TEMP_FACTORS,
)

TEMP_BANDS = ("$<18$", "$18$--$<22$", "$22$--$<26$", "$26$--$30$", "$>30$")
SIZE_BANDS = ("$<5$", "$5$--$<20$", "$20$--$<50$", "$50$--$<150$", "$150$--$<300$", "$\\geq 300$")

FORMULA_TEX = r"""% requires \usepackage{amsmath}
\begin{equation}
F_d \;=\; B_d \cdot \frac{r\!\left(T_{\mathrm{water}}\right)}{100}
        \cdot \mathrm{TF}\!\left(T_{\mathrm{air}}\right)
        \cdot \mathrm{SF}\!\left(\bar{w}_d\right)
\label{eq:feed}
\end{equation}
% F_d: recommended feed (kg/day); B_d: biomass (kg); r: FeedingProfile rate (% biomass/day)
% selected by the water temperature (half-open bands [min,max), narrowest wins, default 3.0 %);
% TF: temperature factor (multiplier 0.10-1.00) on the ambient temperature;
% SF: size factor (multiplier 0.3-3.75) on the current mean weight (g).
"""


def _profiles(from_db: bool):
    if from_db:
        return [(float(p.min_temp_c), float(p.max_temp_c), float(p.feeding_rate_pct))
                for p in FeedingProfile.objects.order_by("min_temp_c")]
    return [(p["min_temp_c"], p["max_temp_c"], p["feeding_rate_pct"]) for p in DEFAULT_FEEDING_PROFILES]


def profiles_tex(rows) -> str:
    lines = ["% requires \\usepackage{booktabs}", "\\begin{table}[htbp]", "\\centering",
             "\\caption{Baseline feeding rate by water-temperature band "
             "(bands are half-open $[T_{\\min}, T_{\\max})$; outside all bands the default of "
             f"{DEFAULT_FEED_RATE_PCT:.1f}\\,\\% is used).}}", "\\label{tab:profiles}",
             "\\begin{tabular}{ccc}", "\\toprule",
             "$T_{\\min}$ ($^\\circ$C) & $T_{\\max}$ ($^\\circ$C) & Feeding rate (\\% biomass/day) \\\\",
             "\\midrule"]
    lines += [f"{lo:g} & {hi:g} & {r:.1f} \\\\" for lo, hi, r in rows]
    lines += ["\\bottomrule", "\\end{tabular}", "\\end{table}", ""]
    return "\n".join(lines)


def factors_tex() -> str:
    def tab(caption, label, head, bands, vals):
        out = ["\\begin{table}[htbp]", "\\centering", f"\\caption{{{caption}}}", f"\\label{{{label}}}",
               "\\begin{tabular}{lc}", "\\toprule", f"{head} & Multiplier \\\\", "\\midrule"]
        out += [f"{b} & {v:.2f} \\\\" for b, v in zip(bands, vals)]
        return out + ["\\bottomrule", "\\end{tabular}", "\\end{table}", ""]
    return "\n".join(
        ["% requires \\usepackage{booktabs}"]
        + tab("Temperature factor $\\mathrm{TF}$ (ambient temperature, $^\\circ$C).", "tab:tf",
              "Ambient temp.", TEMP_BANDS, TEMP_FACTORS)
        + tab("Size factor $\\mathrm{SF}$ (current mean weight, g).", "tab:sf",
              "Mean weight", SIZE_BANDS, SIZE_FACTORS))


class Command(BaseCommand):
    help = "Export FeedingProfile table, factor tables, feed equation and the Gemini prompt for the paper."

    def add_arguments(self, parser):
        parser.add_argument("--out-dir", default=None)
        parser.add_argument("--from-db", action="store_true")

    def handle(self, *args, **opts):
        out = Path(opts["out_dir"]) if opts["out_dir"] else Path(settings.BASE_DIR) / "research" / "method_exports"
        out.mkdir(parents=True, exist_ok=True)
        rows = _profiles(opts["from_db"])
        if not rows:
            self.stdout.write(self.style.WARNING("No FeedingProfile rows in DB; exporting shipped defaults."))
            rows = _profiles(False)

        files = {
            "feeding_profiles.tex": profiles_tex(rows),
            "feed_factors.tex": factors_tex(),
            "feed_formula.tex": FORMULA_TEX,
            "feeding_profiles.md": "| T_min (°C) | T_max (°C) | rate (% biomass/day) |\n|---|---|---|\n"
                                   + "".join(f"| {lo:g} | {hi:g} | {r:.1f} |\n" for lo, hi, r in rows),
        }
        for lang in DISEASE_FORMAT:
            tag = "bn" if lang.startswith("Bengali") else "en"
            files[f"gemini_prompt_{tag}.txt"] = build_system_prompt(lang, "General")
        md = ["# Methods export\n",
              f"Source of profiles: {'database' if opts['from_db'] else 'shipped defaults (DEFAULT_FEEDING_PROFILES)'}.\n",
              f"Fallbacks: default rate {DEFAULT_FEED_RATE_PCT} %, default temperature {DEFAULT_TEMP_C} °C.\n",
              "## Terminology\n",
              "- **TemperatureEfficiency / TF** = `temperature_factor()` — multiplier on the *ambient* temperature.",
              "- **Profile rate** = `r(T_water)` — baseline % of biomass chosen by the *water* temperature.",
              "- The two are different quantities; do not use one name for both.\n",
              "## Parameter provenance (state this in the paper)\n"]
        md += [f"- **{k}**: {v}" for k, v in PARAMETER_PROVENANCE.items()]
        md += ["", "## Files", ""] + [f"- `{n}`" for n in files] + ["- `METHODS_EXPORT.md`", ""]
        files["METHODS_EXPORT.md"] = "\n".join(md)

        for name, text in files.items():
            (out / name).write_text(text, encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(f"[saved] {out / name}"))
