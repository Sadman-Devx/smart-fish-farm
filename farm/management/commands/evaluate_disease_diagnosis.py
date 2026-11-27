
"""
farm/management/commands/evaluate_disease_diagnosis.py

Fish Doctor (Gemini) disease diagnosis evaluation.

Features:
- Constrained JSON and free-text evaluation protocols.
- Seeded, prefix-stable image selection.
- Same-CSV resume: successful results are preserved and new attempts
  are appended to the same CSV.
- Successful images are skipped during resume.
- Failed images are retried during resume.
- HTTP 429 / RESOURCE_EXHAUSTED / quota errors stop evaluation immediately.
- API errors are saved and are not counted as incorrect predictions.
- Reports: Wilson 95% CI, confusion matrix, per-class metrics,
  macro-F1, Cohen's kappa, failure analysis, figure and LaTeX table.

Usage:
    python manage.py evaluate_disease_diagnosis --test-dir /path/to/dataset

Resume latest:
    python manage.py evaluate_disease_diagnosis --test-dir ... --resume-latest

Resume a specific CSV:
    python manage.py evaluate_disease_diagnosis --test-dir ... --resume-csv results/file.csv

Analyze only:
    python manage.py evaluate_disease_diagnosis --analyze-only --csv results/file.csv
"""

from __future__ import annotations

import csv
import json
import random
import time

from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from farm.ai_agent_views import (
    EVAL_MODELS,
    _is_quota_error,
    build_system_prompt,
    extract_disease_name,
    get_gemini_client,
    is_disease_reply,
)

from farm.services import disease_eval as ev

from farm.services.disease_labels import (
    CLASS_LABELS,
    LABELS,
    OTHER,
    folder_to_label,
    lenient_label_in_text,
    strict_label,
)

try:
    from google.genai import types
except ImportError:
    types = None


# ---------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}

SEED = 42

FIELDS = [
    "mode",
    "model",
    "ground_truth",
    "image",
    "predicted_name",
    "predicted_label",
    "confidence",
    "is_correct",
    "lenient_correct",
    "response_time_s",
    "error",
]


CONSTRAINED_SYSTEM = (
    "You are a fish-disease classifier for freshwater aquaculture in South Asia. "
    "Look at the image and choose exactly ONE label from the allowed list. "
    "Choose 'Other / cannot determine' only if no listed class fits."
)


CONSTRAINED_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "label": {
            "type": "STRING",
            "enum": LABELS,
        },
        "confidence": {
            "type": "STRING",
            "enum": ["high", "medium", "low"],
        },
    },
    "required": ["label", "confidence"],
}


FREE_PROMPT = (
    "Please analyze this fish image carefully. Identify any disease, explain the "
    "cause in detail, and provide step-by-step treatment and prevention advice."
)


# ---------------------------------------------------------------------
# Error detection
# ---------------------------------------------------------------------

def is_quota_stop_error(message: str) -> bool:
    """
    Detect errors that must stop the complete evaluation.

    Includes:
    - Gemini daily quota errors
    - HTTP 429
    - RESOURCE_EXHAUSTED
    """

    text = str(message).lower()

    return (
        _is_quota_error(message)
        or "429" in text
        or "resource_exhausted" in text
        or "quota exceeded" in text
        or "quotaexceeded" in text
    )


# ---------------------------------------------------------------------
# Image selection
# ---------------------------------------------------------------------

def select_images(
    class_dir: Path,
    limit: int,
    seed: int = SEED,
) -> list[Path]:
    """
    Seeded shuffle of sorted image files.

    Prefix-stable:
    --limit 20 and --limit 50 select the same first 20 images.
    """

    files = sorted(
        p for p in class_dir.iterdir()
        if p.suffix.lower() in IMAGE_EXTENSIONS
    )

    random.Random(f"{seed}:{class_dir.name}").shuffle(files)

    return files[:limit]


# ---------------------------------------------------------------------
# CSV reading
# ---------------------------------------------------------------------

def read_rows(path: Path) -> list[dict]:
    rows = []

    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)

        for r in reader:
            r["is_correct"] = (
                str(r.get("is_correct", "")).lower() == "true"
            )

            r["lenient_correct"] = (
                str(r.get("lenient_correct", "")).lower() == "true"
            )

            rt = r.get("response_time_s", "")

            r["response_time_s"] = (
                float(rt)
                if rt not in ("", "None", None)
                else None
            )

            r["error"] = r.get("error") or ""

            rows.append(r)

    return rows


# ---------------------------------------------------------------------
# Report helpers
# ---------------------------------------------------------------------

def _pct(x):
    return f"{100 * x:.1f}%"


def write_report(
    rows,
    mode,
    md_path: Path,
    tex_path: Path,
    fig_path: Path | None,
    meta: dict,
):

    o = ev.overall_metrics(rows)
    pcm = ev.per_class_metrics(rows)
    cm = ev.confusion_matrix(rows)
    fa = ev.failure_analysis(rows)
    dn = ev.distinct_names(rows)

    ok, short = ev.meets_sample_requirement(rows)

    vr = ev.valid_rows(rows)

    times = [
        r["response_time_s"]
        for r in vr
        if r.get("response_time_s") is not None
    ]

    lenient = sum(
        1 for r in vr
        if r.get("lenient_correct")
    ) if vr else 0

    errs = [
        r for r in rows
        if r.get("error")
    ]

    # -------------------------------------------------------------
    # Markdown report
    # -------------------------------------------------------------

    with open(md_path, "w", encoding="utf-8") as f:

        f.write(
            f"# Fish Doctor disease diagnosis — evaluation ({mode})\n\n"
        )

        f.write("## 1. Setup\n\n")
        f.write("| Item | Value |\n|---|---|\n")

        for k, v in meta.items():
            f.write(f"| {k} | {v} |\n")

        f.write(
            f"| Images evaluated / API errors | "
            f"{o['n_valid']} / {o['n_errors']} |\n\n"
        )

        if not ok:
            f.write(
                "⚠️ **Sample size below the planned 50 images/class**: "
                + ", ".join(
                    f"{c}: {n}"
                    for c, n in short.items()
                )
                + ". Do not claim the 350-image protocol until this is fixed.\n\n"
            )

        # Overall metrics

        f.write("## 2. Overall\n\n")

        f.write(
            f"- Accuracy: **{o['correct']}/{o['n_valid']} = "
            f"{_pct(o['accuracy'])}** "
            f"(95% Wilson CI "
            f"{_pct(o['accuracy_ci_low'])}–"
            f"{_pct(o['accuracy_ci_high'])})\n"
        )

        f.write(
            f"- Macro-F1: {o['macro_f1']:.3f}; "
            f"macro-recall: {o['macro_recall']:.3f}; "
            f"Cohen's κ: {o['kappa']:.3f}\n"
        )

        f.write(
            f"- Predicted 'Other / cannot determine' or ambiguous: "
            f"{_pct(o['other_rate'])}\n"
        )

        if times:
            f.write(
                f"- Mean response time: "
                f"{sum(times) / len(times):.2f} s per image\n"
            )

        if mode == "free" and vr:
            f.write(
                f"- Legacy lenient keyword-anywhere accuracy: "
                f"{lenient}/{len(vr)} = "
                f"{_pct(lenient / len(vr))} "
                f"(inflated; do not report as the main result)\n"
            )

        f.write(
            f"- Distinct raw name strings: "
            f"{dn['distinct_name_strings']} over "
            f"{dn['n_images']} images -> "
            f"collapse to {dn['distinct_labels']} labels\n\n"
        )

        # Per-class metrics

        f.write(
            "## 3. Per-class (recall with 95% Wilson CI)\n\n"
        )

        f.write(
            "| Class | n | Precision | Recall [95% CI] | F1 |\n"
            "|---|---|---|---|---|\n"
        )

        for m in pcm:
            f.write(
                f"| {m['class']} | {m['support']} | "
                f"{m['precision']:.3f} | "
                f"{m['recall']:.3f} "
                f"[{m['recall_ci_low']:.2f}, "
                f"{m['recall_ci_high']:.2f}] | "
                f"{m['f1']:.3f} |\n"
            )

        # Confusion matrix

        f.write(
            "\n## 4. Confusion matrix "
            "(rows = true, columns = predicted)\n\n"
        )

        f.write(
            "| true \\ pred | "
            + " | ".join(LABELS)
            + " |\n|"
            + "---|" * (len(LABELS) + 1)
            + "\n"
        )

        for t in CLASS_LABELS:
            f.write(
                f"| {t} | "
                + " | ".join(
                    str(cm[t][p])
                    for p in LABELS
                )
                + " |\n"
            )

        # Failure analysis

        f.write(
            "\n## 5. Failure analysis (weakest class first)\n\n"
        )

        for d in fa:

            conf = ", ".join(
                f"{p} ×{k}"
                for p, k in d["confused_with"]
            ) or "—"

            f.write(
                f"- **{d['class']}**: "
                f"recall {_pct(d['recall'])} "
                f"({d['correct']}/{d['support']}); "
                f"mostly confused with: {conf}\n"
            )

        f.write(
            "\nLook at the actual images of the weakest class before "
            "writing the explanation: the table shows *what* it was "
            "mistaken for, not *why*.\n"
        )

        # Abstract

        f.write(
            "\n## 6. Abstract sentence "
            "(generated from this CSV)\n\n> "
            + ev.abstract_snippet(rows, mode)
            + "\n"
        )

        # API errors

        if errs:

            f.write(
                f"\n## 7. API errors ({len(errs)})\n\n"
            )

            for r in errs[:50]:
                f.write(
                    f"- {r['image']}: {r['error'][:140]}\n"
                )

    # -------------------------------------------------------------
    # LaTeX table
    # -------------------------------------------------------------

    lines = [
        "% requires \\usepackage{booktabs}",
        "\\begin{table}[htbp]",
        "\\centering",
        (
            f"\\caption{{Per-class diagnosis performance ({mode}); "
            f"$n={o['n_valid']}$, accuracy {_pct(o['accuracy'])} "
            f"(95\\% Wilson CI "
            f"{_pct(o['accuracy_ci_low'])}--"
            f"{_pct(o['accuracy_ci_high'])}).}}"
        ),
        "\\label{tab:disease}",
        "\\begin{tabular}{lcccc}",
        "\\toprule",
        "Class & $n$ & Precision & Recall [95\\% CI] & F1 \\\\",
        "\\midrule",
    ]

    for m in pcm:

        lines.append(
            f"{m['class']} & {m['support']} & "
            f"{m['precision']:.2f} & "
            f"{m['recall']:.2f} "
            f"[{m['recall_ci_low']:.2f}, "
            f"{m['recall_ci_high']:.2f}] & "
            f"{m['f1']:.2f} \\\\"
        )

    lines += [
        "\\bottomrule",
        "\\end{tabular}",
        "\\end{table}",
        "",
    ]

    tex_path.write_text(
        "\n".join(lines),
        encoding="utf-8",
    )

    # -------------------------------------------------------------
    # Confusion matrix figure
    # -------------------------------------------------------------

    if fig_path is not None and vr:

        try:
            import matplotlib

            matplotlib.use("Agg")

            import matplotlib.pyplot as plt
            import numpy as np

            arr = np.array([
                [cm[t][p] for p in LABELS]
                for t in CLASS_LABELS
            ])

            fig, ax = plt.subplots(figsize=(8, 5.5))

            ax.imshow(arr, cmap="Blues")

            ax.set_xticks(
                range(len(LABELS)),
                LABELS,
                rotation=40,
                ha="right",
                fontsize=8,
            )

            ax.set_yticks(
                range(len(CLASS_LABELS)),
                CLASS_LABELS,
                fontsize=8,
            )

            for i in range(arr.shape[0]):
                for j in range(arr.shape[1]):

                    ax.text(
                        j,
                        i,
                        int(arr[i, j]),
                        ha="center",
                        va="center",
                        fontsize=8,
                        color=(
                            "white"
                            if arr[i, j] > arr.max() / 2
                            else "black"
                        ),
                    )

            ax.set_xlabel("Predicted", fontsize=9)
            ax.set_ylabel("True", fontsize=9)

            fig.tight_layout()

            fig.savefig(
                fig_path,
                dpi=300,
            )

            plt.close(fig)

        except Exception as e:
            print(f"[warning] Could not generate confusion matrix: {e}")


# ---------------------------------------------------------------------
# Django management command
# ---------------------------------------------------------------------

class Command(BaseCommand):

    help = (
        "Evaluate Fish Doctor (Gemini) disease diagnosis: "
        "constrained-label and free-text protocols."
    )

    # -----------------------------------------------------------------
    # Arguments
    # -----------------------------------------------------------------

    def add_arguments(self, p):

        p.add_argument(
            "--test-dir",
            type=str,
            help="Folder with one subfolder per class.",
        )

        p.add_argument(
            "--mode",
            choices=["constrained", "free"],
            default="constrained",
        )

        p.add_argument(
            "--limit",
            type=int,
            default=50,
            help="Images per class (default 50).",
        )

        p.add_argument(
            "--language",
            default="English",
            choices=["English", "Bengali (Bangla)"],
        )

        p.add_argument(
            "--species",
            default="General",
        )

        p.add_argument(
            "--model",
            default=None,
            help="Pin ONE model (recommended for the paper).",
        )

        p.add_argument(
            "--sleep",
            type=float,
            default=8.0,
        )

        p.add_argument(
            "--seed",
            type=int,
            default=SEED,
        )

        p.add_argument(
            "--out-dir",
            default=None,
        )

        p.add_argument(
            "--resume-csv",
            default=None,
        )

        p.add_argument(
            "--resume-latest",
            action="store_true",
        )

        p.add_argument(
            "--analyze-only",
            action="store_true",
            help="Only build the report from --csv.",
        )

        p.add_argument(
            "--csv",
            default=None,
            help="CSV for --analyze-only.",
        )

    # -----------------------------------------------------------------
    # Main handler
    # -----------------------------------------------------------------

    def handle(self, *a, **o):

        out_dir = (
            Path(o["out_dir"])
            if o["out_dir"]
            else (
                Path(settings.BASE_DIR)
                / "research"
                / "disease_diagnosis_eval"
                / "results"
            )
        )

        out_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")

        # -------------------------------------------------------------
        # Analyze-only mode
        # -------------------------------------------------------------

        if o["analyze_only"]:

            if not o["csv"]:
                raise CommandError(
                    "--analyze-only needs --csv"
                )

            csv_file = Path(o["csv"])

            if not csv_file.exists():
                raise CommandError(
                    f"CSV not found: {csv_file}"
                )

            rows = read_rows(csv_file)

            for mode in sorted({
                r["mode"] for r in rows
            }):

                sub = [
                    r for r in rows
                    if r["mode"] == mode
                ]

                self._report(
                    sub,
                    mode,
                    out_dir,
                    ts,
                    {"Source CSV": str(csv_file)},
                )

            return

        # -------------------------------------------------------------
        # Validate dependencies and dataset
        # -------------------------------------------------------------

        if types is None:
            raise CommandError(
                "google-genai not installed. "
                "Run: pip install google-genai"
            )

        if not o["test_dir"]:
            raise CommandError(
                "--test-dir is required"
            )

        if o["limit"] < 1:
            raise CommandError(
                "--limit must be at least 1"
            )

        test_dir = Path(o["test_dir"])

        if not test_dir.exists():
            raise CommandError(
                f"--test-dir not found: {test_dir}"
            )

        # -------------------------------------------------------------
        # Find class folders
        # -------------------------------------------------------------

        class_dirs = []

        for d in sorted(
            x for x in test_dir.iterdir()
            if x.is_dir()
        ):

            lab = folder_to_label(d.name)

            if lab is None:

                self.stdout.write(
                    self.style.WARNING(
                        f"[skip] unknown class folder: {d.name}"
                    )
                )

            else:
                class_dirs.append((d, lab))

        if not class_dirs:
            raise CommandError(
                f"No known class folders in {test_dir}"
            )

        # -------------------------------------------------------------
        # SAME CSV RESUME LOGIC
        # -------------------------------------------------------------

        resume = o["resume_csv"]

        if o["resume_latest"] and not resume:

            found = sorted(
                out_dir.glob("disease_diagnosis_eval_*.csv"),
                key=lambda p: p.stat().st_mtime,
            )

            resume = (
                str(found[-1])
                if found
                else None
            )

        mode = o["mode"]

        if resume:

            csv_path = Path(resume)

            if not csv_path.is_absolute():
                csv_path = Path(settings.BASE_DIR) / csv_path

            if not csv_path.exists():
                raise CommandError(
                    f"Resume CSV not found: {csv_path}"
                )

            self.stdout.write(
                self.style.SUCCESS(
                    f"[resume] Using existing CSV: {csv_path}"
                )
            )

            prior = read_rows(csv_path)

            # Prevent accidentally mixing evaluation modes.
            existing_modes = {
                r["mode"]
                for r in prior
                if r.get("mode")
            }

            if existing_modes and existing_modes != {mode}:
                raise CommandError(
                    f"CSV contains mode(s) {existing_modes}, "
                    f"but current mode is '{mode}'. "
                    "Use the correct CSV or start a new evaluation."
                )

            # Only successful images are considered completed.
            # Error rows will be retried.
            done = {
                (
                    r["mode"],
                    r["ground_truth"],
                    r["image"],
                )
                for r in prior
                if not r["error"]
            }

            rows = prior

            self.stdout.write(
                self.style.SUCCESS(
                    f"[resume] Successful images already completed: "
                    f"{len(done)}"
                )
            )

        else:

            csv_path = (
                out_dir
                / f"disease_diagnosis_eval_{ts}.csv"
            )

            done = set()
            rows = []

            self.stdout.write(
                self.style.SUCCESS(
                    f"[new] Creating CSV: {csv_path}"
                )
            )

        # -------------------------------------------------------------
        # Prepare model and Gemini client
        # -------------------------------------------------------------

        client = get_gemini_client()

        models = (
            [o["model"]]
            if o["model"]
            else list(EVAL_MODELS)
        )

        system_prompt = build_system_prompt(
            o["language"],
            o["species"],
        )

        # -------------------------------------------------------------
        # Open CSV in append mode for resume
        # -------------------------------------------------------------

        file_exists = (
            csv_path.exists()
            and csv_path.stat().st_size > 0
        )

        quota_hit = False

        try:

            with open(
                csv_path,
                "a" if file_exists else "w",
                newline="",
                encoding="utf-8",
            ) as fh:

                writer = csv.DictWriter(
                    fh,
                    fieldnames=FIELDS,
                    extrasaction="ignore",
                )

                # Write header only for a new/empty CSV.
                if not file_exists:
                    writer.writeheader()
                    fh.flush()

                # -----------------------------------------------------
                # Evaluate images
                # -----------------------------------------------------

                for d, label in class_dirs:

                    if quota_hit:
                        break

                    images = select_images(
                        d,
                        o["limit"],
                        o["seed"],
                    )

                    self.stdout.write(
                        f"\n[folder] {d.name} "
                        f"({len(images)} selected images)"
                    )

                    for img in images:

                        image_key = (
                            mode,
                            label,
                            img.name,
                        )

                        # Skip previously successful images.
                        if image_key in done:

                            self.stdout.write(
                                f"  [skip] {img.name}"
                            )

                            continue

                        # Run diagnosis.
                        row = self.diagnose(
                            client,
                            mode,
                            models,
                            system_prompt,
                            img,
                            label,
                        )

                        # Save every attempt immediately.
                        writer.writerow(row)
                        fh.flush()

                        # Keep all attempts in memory for reporting.
                        rows.append(row)

                        # -------------------------------------------------
                        # API error handling
                        # -------------------------------------------------

                        if row["error"]:

                            self.stdout.write(
                                self.style.ERROR(
                                    f"  [error] {img.name}: "
                                    f"{row['error'][:180]}"
                                )
                            )

                            # Stop immediately on 429/quota.
                            if is_quota_stop_error(row["error"]):

                                quota_hit = True

                                self.stdout.write(
                                    self.style.ERROR(
                                        "\n[quota] API quota/rate limit "
                                        "detected. Evaluation stopped."
                                    )
                                )

                                break

                            # Other API errors, such as 503,
                            # are saved and the next image is attempted.
                            time.sleep(o["sleep"])

                            continue

                        # -------------------------------------------------
                        # Successful result
                        # -------------------------------------------------

                        done.add(image_key)

                        mark = (
                            "OK "
                            if row["is_correct"]
                            else "BAD"
                        )

                        self.stdout.write(
                            f"  {mark} [{label}] "
                            f"{img.name} -> "
                            f"{row['predicted_label']}"
                        )

                        time.sleep(o["sleep"])

        except KeyboardInterrupt:

            self.stdout.write(
                self.style.WARNING(
                    "\n[interrupted] Progress has been saved "
                    "in the same CSV."
                )
            )

        # -------------------------------------------------------------
        # Final status
        # -------------------------------------------------------------

        if quota_hit:

            self.stdout.write(
                self.style.WARNING(
                    "[quota] Daily quota reached. "
                    "Wait for quota reset, then run again "
                    "with --resume-latest."
                )
            )

        # -------------------------------------------------------------
        # Generate report
        # -------------------------------------------------------------

        meta = {
            "Mode": mode,
            "Models": ", ".join(models),
            "Seed": o["seed"],
            "Images/class requested": o["limit"],
            "Language": o["language"],
            "Dataset": str(test_dir),
            "CSV": str(csv_path),
            "Resume": bool(resume),
        }

        self._report(
            [
                r for r in rows
                if r["mode"] == mode
            ],
            mode,
            out_dir,
            ts,
            meta,
        )

        self.stdout.write(
            self.style.SUCCESS(
                f"\n[CSV] Results saved to: {csv_path}"
            )
        )

    # -----------------------------------------------------------------
    # Report generation
    # -----------------------------------------------------------------

    def _report(
        self,
        rows,
        mode,
        out_dir,
        ts,
        meta,
    ):

        md = (
            out_dir
            / f"disease_diagnosis_report_{mode}_{ts}.md"
        )

        tex = (
            out_dir
            / f"disease_diagnosis_table_{mode}_{ts}.tex"
        )

        fig = (
            out_dir
            / f"disease_confusion_{mode}_{ts}.png"
        )

        write_report(
            rows,
            mode,
            md,
            tex,
            fig,
            meta,
        )

        for p in (md, tex, fig):

            self.stdout.write(
                self.style.SUCCESS(
                    f"[saved] {p}"
                )
            )

        self.stdout.write(
            ev.abstract_snippet(rows, mode)
        )

    # -----------------------------------------------------------------
    # Gemini diagnosis
    # -----------------------------------------------------------------

    def diagnose(
        self,
        client,
        mode,
        models,
        system_prompt,
        img_path: Path,
        label: str,
    ) -> dict:

        base = {
            "mode": mode,
            "model": "",
            "ground_truth": label,
            "image": img_path.name,
            "predicted_name": "",
            "predicted_label": OTHER,
            "confidence": "",
            "is_correct": False,
            "lenient_correct": False,
            "response_time_s": None,
            "error": "",
        }

        # -------------------------------------------------------------
        # Read image
        # -------------------------------------------------------------

        try:

            data = img_path.read_bytes()

        except Exception as e:

            base["error"] = (
                f"failed to read image: {e}"
            )

            return base

        mime = {
            ".png": "image/png",
            ".webp": "image/webp",
        }.get(
            img_path.suffix.lower(),
            "image/jpeg",
        )

        # -------------------------------------------------------------
        # Prepare request
        # -------------------------------------------------------------

        text = (
            CONSTRAINED_SYSTEM
            if mode == "constrained"
            else FREE_PROMPT
        )

        contents = [
            types.Content(
                role="user",
                parts=[
                    types.Part(
                        inline_data=types.Blob(
                            mime_type=mime,
                            data=data,
                        )
                    ),
                    types.Part(
                        text=(
                            "Classify this fish image."
                            if mode == "constrained"
                            else text
                        )
                    ),
                ],
            )
        ]

        if mode == "constrained":

            cfg = types.GenerateContentConfig(
                system_instruction=CONSTRAINED_SYSTEM,
                temperature=0,
                response_mime_type="application/json",
                response_schema=CONSTRAINED_SCHEMA,
            )

        else:

            cfg = types.GenerateContentConfig(
                system_instruction=system_prompt,
            )

        errors = []

        # -------------------------------------------------------------
        # Model request
        # -------------------------------------------------------------

        for m in models:

            t0 = time.monotonic()

            try:

                resp = client.models.generate_content(
                    model=m,
                    contents=contents,
                    config=cfg,
                )

                elapsed = time.monotonic() - t0

                reply = resp.text or ""

                base.update(
                    model=m,
                    response_time_s=round(elapsed, 2),
                )

                # -----------------------------------------------------
                # Constrained JSON response
                # -----------------------------------------------------

                if mode == "constrained":

                    try:

                        obj = json.loads(reply)

                        name = str(
                            obj.get("label", "")
                        )

                        base["confidence"] = str(
                            obj.get("confidence", "")
                        )

                    except (
                        ValueError,
                        AttributeError,
                    ):

                        base["error"] = (
                            f"unparseable JSON: {reply[:80]!r}"
                        )

                        return base

                    base["predicted_name"] = name

                    base["predicted_label"] = (
                        name
                        if name in LABELS
                        else OTHER
                    )

                # -----------------------------------------------------
                # Free-text response
                # -----------------------------------------------------

                else:

                    name = (
                        extract_disease_name(reply)
                        if is_disease_reply(reply)
                        else "Healthy / no disease detected"
                    )

                    base["predicted_name"] = name

                    base["predicted_label"] = strict_label(
                        name
                    )

                    base["lenient_correct"] = (
                        lenient_label_in_text(
                            label,
                            reply,
                        )
                    )

                # -----------------------------------------------------
                # Correctness
                # -----------------------------------------------------

                base["is_correct"] = (
                    base["predicted_label"] == label
                )

                return base

            except Exception as e:

                error_message = str(e)

                # -----------------------------------------------------
                # IMPORTANT: Stop fallback on 429/quota errors.
                # Return immediately so handle() can save the row
                # and stop the complete evaluation.
                # -----------------------------------------------------

                if is_quota_stop_error(error_message):

                    base["model"] = m

                    base["error"] = (
                        f"{m}: {error_message}"
                    )

                    return base

                # Non-quota error: try next model if available.
                errors.append(
                    f"{m}: {error_message}"
                )

        # -------------------------------------------------------------
        # All models failed
        # -------------------------------------------------------------

        base["error"] = (
            " | ".join(errors)
            if errors
            else "all models failed"
        )

        return base
