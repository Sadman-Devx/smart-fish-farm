"""Offline tests for the disease-diagnosis evaluation (no network, no API key)."""
import csv
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase

from farm import ai_agent_views as av
from farm.management.commands import evaluate_disease_diagnosis as cmd
from farm.services import disease_eval as ev
from farm.services import disease_labels as dl


def _row(gt, pred, name=None, error=""):
    return {"ground_truth": gt, "predicted_label": pred,
            "predicted_name": name or pred, "error": error}


class LabelTests(SimpleTestCase):
    def test_folder_mapping(self):
        self.assertEqual(dl.folder_to_label("Fungal diseases  - Saprolegniasis"), dl.FUNGAL)
        self.assertEqual(dl.folder_to_label("Healthy Fish"), dl.HEALTHY)
        self.assertIsNone(dl.folder_to_label("Unknown folder"))

    def test_strict_label_single_match(self):
        self.assertEqual(dl.strict_label("Saprolegniasis (fungal infection)"), dl.FUNGAL)
        self.assertEqual(dl.strict_label("White Tail Disease"), dl.WHITE_TAIL)

    def test_strict_label_ambiguous_or_empty_is_other(self):
        self.assertEqual(dl.strict_label("Bacterial or fungal infection"), dl.OTHER)
        self.assertEqual(dl.strict_label("Unknown"), dl.OTHER)
        self.assertEqual(dl.strict_label(""), dl.OTHER)

    def test_exact_enum_label_passes_through(self):
        for lab in dl.LABELS:
            self.assertEqual(dl.strict_label(lab), lab)

    def test_lenient_is_more_permissive_than_strict(self):
        reply = "Looks like Aeromonas, but fungal growth is possible too."
        self.assertTrue(dl.lenient_label_in_text(dl.FUNGAL, reply))
        self.assertEqual(dl.strict_label("Aeromonas or fungal"), dl.OTHER)


class MetricTests(SimpleTestCase):
    def test_wilson_known_values(self):
        lo, hi = ev.wilson_ci(8, 10)
        self.assertAlmostEqual(lo, 0.4902, places=3)
        self.assertAlmostEqual(hi, 0.9433, places=3)
        self.assertEqual(ev.wilson_ci(0, 0), (0.0, 0.0))
        lo0, hi0 = ev.wilson_ci(0, 10)
        self.assertEqual(lo0, 0.0)
        self.assertGreater(hi0, 0.25)       # 0 % is never "certainly 0"

    def test_metrics_and_errors_excluded(self):
        rows = ([_row(dl.FUNGAL, dl.FUNGAL)] * 3 + [_row(dl.FUNGAL, dl.PARASITIC)]
                + [_row(dl.PARASITIC, dl.PARASITIC)] * 2
                + [_row(dl.PARASITIC, dl.OTHER, error="429")])
        o = ev.overall_metrics(rows)
        self.assertEqual((o["n_valid"], o["n_errors"], o["correct"]), (6, 1, 5))
        pcm = {m["class"]: m for m in ev.per_class_metrics(rows)}
        self.assertEqual(pcm[dl.FUNGAL]["support"], 4)
        self.assertAlmostEqual(pcm[dl.FUNGAL]["recall"], 0.75)
        self.assertAlmostEqual(pcm[dl.PARASITIC]["precision"], 2 / 3)
        self.assertAlmostEqual(pcm[dl.PARASITIC]["recall"], 1.0)

    def test_kappa_perfect_and_chance(self):
        perfect = [_row(c, c) for c in dl.CLASS_LABELS for _ in range(5)]
        self.assertAlmostEqual(ev.cohens_kappa(perfect), 1.0)
        const = [_row(c, dl.HEALTHY) for c in dl.CLASS_LABELS for _ in range(5)]
        self.assertAlmostEqual(ev.cohens_kappa(const), 0.0)

    def test_failure_analysis_orders_worst_first(self):
        rows = [_row(dl.WHITE_TAIL, dl.OTHER)] * 4 + [_row(dl.HEALTHY, dl.HEALTHY)] * 4
        fa = ev.failure_analysis(rows)
        self.assertEqual(fa[0]["class"], dl.WHITE_TAIL)
        self.assertEqual(fa[0]["recall"], 0.0)
        self.assertEqual(fa[0]["confused_with"][0], (dl.OTHER, 4))

    def test_distinct_names_single_denominator(self):
        rows = [_row(dl.FUNGAL, dl.FUNGAL, name=n) for n in ("Fungal", "fungal ", "Saprolegnia")]
        d = ev.distinct_names(rows)
        self.assertEqual((d["n_images"], d["distinct_name_strings"], d["distinct_labels"]), (3, 2, 1))

    def test_sample_requirement(self):
        rows = [_row(c, c) for c in dl.CLASS_LABELS for _ in range(50)]
        self.assertTrue(ev.meets_sample_requirement(rows)[0])
        ok, short = ev.meets_sample_requirement(rows[:-1])
        self.assertFalse(ok)
        self.assertEqual(short, {dl.WHITE_TAIL: 49})

    def test_abstract_snippet_uses_data(self):
        rows = [_row(dl.HEALTHY, dl.HEALTHY)] * 9 + [_row(dl.HEALTHY, dl.OTHER)]
        s = ev.abstract_snippet(rows, "constrained")
        self.assertIn("10 labelled images", s)
        self.assertIn("90.0%", s)


class ProductionHelperTests(SimpleTestCase):
    def test_no_stale_models(self):
        self.assertNotIn("models/gemini-2.5-flash-lite-preview", av.GEMINI_MODELS)
        self.assertFalse([m for m in av.GEMINI_MODELS if "gemma" in m])
        self.assertEqual(av.EVAL_MODELS, av.GEMINI_MODELS)

    def test_is_disease_reply_no_false_positive(self):
        self.assertFalse(av.is_disease_reply("Use water treatment and aerate the pond."))
        self.assertFalse(av.is_disease_reply("পানির চিকিৎসা করুন"))
        self.assertTrue(av.is_disease_reply("🔍 **Disease**\nAeromoniasis — confidence: high"))


class _FakeModels:
    def __init__(self, fn):
        self.fn, self.calls = fn, []

    def generate_content(self, model, contents, config):
        self.calls.append((model, config))
        return SimpleNamespace(text=self.fn(model, contents, config))


class CommandTests(SimpleTestCase):
    def _dataset(self, root, per_class=4):
        for folder in ("Healthy Fish", "Fungal diseases - Saprolegniasis"):
            d = Path(root) / folder
            d.mkdir()
            for i in range(per_class):
                (d / f"img{i}.jpg").write_bytes(b"\xff\xd8fake")
        (Path(root) / "junk").mkdir()

    def test_select_images_seeded_and_prefix_stable(self):
        with tempfile.TemporaryDirectory() as t:
            self._dataset(t, 10)
            d = Path(t) / "Healthy Fish"
            a, b = cmd.select_images(d, 3), cmd.select_images(d, 6)
            self.assertEqual(a, b[:3])
            self.assertEqual(a, cmd.select_images(d, 3))
            self.assertNotEqual(a, sorted(d.iterdir())[:3])   # not alphabetical

    def test_constrained_run_end_to_end_and_resume(self):
        def answer(model, contents, config):
            lab = dl.HEALTHY if True else ""
            return json.dumps({"label": lab, "confidence": "high"})

        fake = SimpleNamespace(models=_FakeModels(answer))
        with tempfile.TemporaryDirectory() as t, tempfile.TemporaryDirectory() as out:
            self._dataset(t, 4)
            with mock.patch.object(cmd, "get_gemini_client", return_value=fake):
                call_command("evaluate_disease_diagnosis", test_dir=t, limit=3, sleep=0,
                             out_dir=out, stdout=mock.MagicMock())
            csvs = list(Path(out).glob("disease_diagnosis_eval_*.csv"))
            self.assertEqual(len(csvs), 1)
            rows = cmd.read_rows(csvs[0])
            self.assertEqual(len(rows), 6)                       # 2 classes x 3
            self.assertEqual(sum(r["is_correct"] for r in rows), 3)   # healthy class only
            cfg = fake.models.calls[0][1]
            self.assertEqual(cfg.response_mime_type, "application/json")
            self.assertEqual(cfg.response_schema["properties"]["label"]["enum"], dl.LABELS)
            self.assertTrue(list(Path(out).glob("*.tex")))
            n_calls = len(fake.models.calls)

            # resume with a larger limit: only the new images are requested
            with mock.patch.object(cmd, "get_gemini_client", return_value=fake):
                call_command("evaluate_disease_diagnosis", test_dir=t, limit=4, sleep=0,
                             out_dir=out, resume_csv=str(csvs[0]), stdout=mock.MagicMock())
            self.assertEqual(len(fake.models.calls) - n_calls, 2)

    def test_free_mode_uses_strict_label_and_flags_lenient(self):
        reply = ("🔍 **Saprolegniasis — confidence: high**\n🦠 cause\n💊 treatment\n"
                 "Also mentions viral signs.")
        fake = SimpleNamespace(models=_FakeModels(lambda *a: reply))
        with tempfile.TemporaryDirectory() as t:
            self._dataset(t, 1)
            c = cmd.Command()
            img = next((Path(t) / "Fungal diseases - Saprolegniasis").iterdir())
            row = c.diagnose(fake, "free", ["m"], "sys", img, dl.FUNGAL)
            self.assertEqual(row["predicted_label"], dl.FUNGAL)
            self.assertTrue(row["is_correct"])
            row2 = c.diagnose(fake, "free", ["m"], "sys", img, dl.WHITE_TAIL)
            self.assertFalse(row2["is_correct"])        # strict: not credited
            self.assertTrue(row2["lenient_correct"])    # legacy: 'viral' anywhere -> credited

    def test_errors_and_bad_json_are_not_predictions(self):
        def boom(*a):
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        with tempfile.TemporaryDirectory() as t:
            self._dataset(t, 1)
            img = next((Path(t) / "Healthy Fish").iterdir())
            c = cmd.Command()
            row = c.diagnose(SimpleNamespace(models=_FakeModels(boom)), "constrained", ["m"], "s", img, dl.HEALTHY)
            self.assertIn("429", row["error"])
            row = c.diagnose(SimpleNamespace(models=_FakeModels(lambda *a: "not json")),
                             "constrained", ["m"], "s", img, dl.HEALTHY)
            self.assertIn("unparseable", row["error"])

    def test_analyze_only(self):
        with tempfile.TemporaryDirectory() as out:
            p = Path(out) / "x.csv"
            with open(p, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=cmd.FIELDS)
                w.writeheader()
                for i in range(4):
                    w.writerow({"mode": "constrained", "model": "m", "ground_truth": dl.FUNGAL,
                                "image": f"{i}.jpg", "predicted_name": dl.FUNGAL,
                                "predicted_label": dl.FUNGAL if i else dl.OTHER,
                                "confidence": "high", "is_correct": bool(i), "lenient_correct": False,
                                "response_time_s": 1.0, "error": ""})
            call_command("evaluate_disease_diagnosis", analyze_only=True, csv=str(p),
                         out_dir=out, stdout=mock.MagicMock())
            md = next(Path(out).glob("disease_diagnosis_report_constrained_*.md")).read_text(encoding="utf-8")
            self.assertIn("3/4 = 75.0%", md)
            self.assertIn("below the planned 50 images/class", md)
