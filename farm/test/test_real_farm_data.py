"""Tests for the real-farm-data import and evaluation. Fixture numbers are made up
for testing the code path only; they are NOT farm data."""
import csv
import tempfile
from datetime import date
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from accounts.models import User
from farm.models import FeedLog, FishBatch, GrowthRecord, Pond, WeatherRecord
from farm.services import farm_data_import as fdi
from farm.services import real_data_eval as rd


def _write(folder, name, header, rows):
    with open(Path(folder) / name, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def make_dataset(d, **over):
    _write(d, "batches.csv", ["batch_ref", "pond", "species", "stocking_date", "initial_count",
                              "initial_avg_weight_g", "notes"],
           over.get("batches", [["A1", "P1", "tilapia", "2026-01-01", "100", "100", ""]]))
    _write(d, "growth.csv", ["batch_ref", "date", "avg_weight_g", "surviving_count"],
           over.get("growth", [["A1", "2026-01-31", "200", "98"]]))
    _write(d, "feed.csv", ["batch_ref", "date", "feed_kg"],
           over.get("feed", [["A1", "2026-01-10", "4.8"], ["A1", "2026-01-20", "4.8"], ["A1", "2026-01-30", "4.8"]]))
    if "water" in over:
        _write(d, "water.csv", ["pond", "timestamp", "water_temp_c", "dissolved_oxygen_mg_l", "ph"], over["water"])


class ValidationTests(TestCase):
    def check(self, **over):
        with tempfile.TemporaryDirectory() as d:
            make_dataset(d, **over)
            return fdi.parse_and_validate(Path(d))[1]

    def test_clean_dataset(self):
        rep = self.check()
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(rep.counts["feed"], 3)

    def test_errors(self):
        self.assertIn("unknown batch_ref", " ".join(self.check(growth=[["ZZ", "2026-01-31", "200", "98"]]).errors))
        self.assertIn("species", " ".join(self.check(batches=[["A1", "P1", "shark", "2026-01-01", "100", "100", ""]]).errors))
        self.assertIn("before stocking", " ".join(self.check(growth=[["A1", "2025-12-01", "200", "98"]]).errors))
        self.assertIn("future", " ".join(self.check(growth=[["A1", "2099-01-01", "200", "98"]]).errors))
        self.assertIn("surviving_count", " ".join(self.check(growth=[["A1", "2026-01-31", "200", "101"]]).errors))
        self.assertIn("duplicate", " ".join(self.check(feed=[["A1", "2026-01-10", "1"], ["A1", "2026-01-10", "2"]]).errors))
        self.assertIn("plausible", " ".join(self.check(growth=[["A1", "2026-01-31", "99999", "98"]]).errors))

    def test_missing_required_file(self):
        with tempfile.TemporaryDirectory() as d:
            rep = fdi.parse_and_validate(Path(d))[1]
            self.assertIn("required file is missing", " ".join(rep.errors))

    def test_warnings_do_not_block(self):
        rep = self.check(growth=[["A1", "2026-01-10", "200", "90"], ["A1", "2026-01-20", "210", "95"]])
        self.assertTrue(rep.ok)
        self.assertTrue(any("increased" in w for w in rep.warnings))


class ImportAndEvalTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="f", email="f@x.com", password="x")

    def run_import(self, d, **kw):
        return fdi.import_folder(Path(d), self.user, "farmA", **kw)

    def test_dry_run_writes_nothing_and_errors_block_everything(self):
        with tempfile.TemporaryDirectory() as d:
            make_dataset(d)
            self.assertTrue(self.run_import(d, dry_run=True).ok)
            self.assertEqual(FishBatch.objects.count(), 0)
        with tempfile.TemporaryDirectory() as d:
            make_dataset(d, feed=[["A1", "2026-01-10", "-5"]])
            rep = self.run_import(d)
            self.assertFalse(rep.ok)
            self.assertEqual((FishBatch.objects.count(), GrowthRecord.objects.count()), (0, 0))

    def test_import_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            make_dataset(d)
            self.assertTrue(self.run_import(d).written)
            self.run_import(d)
            self.assertEqual((Pond.objects.count(), FishBatch.objects.count(),
                              GrowthRecord.objects.count(), FeedLog.objects.count()), (1, 1, 1, 3))
            b = FishBatch.objects.get()
            self.assertTrue(b.notes.startswith("[IMPORT:farmA][A1]"))

    def test_fcr_known_value(self):
        with tempfile.TemporaryDirectory() as d:
            make_dataset(d)
            self.run_import(d)
        s = rd.batch_stats(rd.tagged_batches("farmA")[0])
        self.assertEqual(s["days"], 30)
        self.assertAlmostEqual(s["gain_kg"], 9.6)          # 98*200g - 100*100g
        self.assertAlmostEqual(s["feed_kg"], 14.4)
        self.assertAlmostEqual(s["fcr"], 1.5)
        self.assertAlmostEqual(s["survival"], 0.98)

    def test_feed_after_last_weighing_not_counted(self):
        with tempfile.TemporaryDirectory() as d:
            make_dataset(d, feed=[["A1", "2026-01-10", "4.8"], ["A1", "2026-02-15", "99"]])
            self.run_import(d)
        self.assertAlmostEqual(rd.batch_stats(rd.tagged_batches("farmA")[0])["feed_kg"], 4.8)

    def test_feed_model_comparison_uses_only_days_with_temperature(self):
        with tempfile.TemporaryDirectory() as d:
            make_dataset(d, water=[["P1", "2026-01-09T08:00", "28", "6", "7.5"]])
            self.run_import(d)
        fm = rd.batch_stats(rd.tagged_batches("farmA")[0])["feed_model"]
        self.assertEqual((fm["feed_days"], fm["days_compared"]), (3, 1))   # only 01-10 is within 1 day
        self.assertAlmostEqual(fm["actual_kg"], 4.8)
        # 01-10: weight interpolated 100 -> 200 over 30 d = 130 g; 100 fish; 28 C -> rate 4 %, TF 1.0, SF(130)=1.0
        self.assertAlmostEqual(fm["recommended_kg"], 100 * 130 / 1000 * 0.04, places=4)

    def test_interpolation_helpers(self):
        recs = [(date(2026, 1, 31), 200.0)]
        self.assertEqual(rd.interp_weight(date(2026, 1, 1), date(2026, 1, 1), 100.0, recs), 100.0)
        self.assertEqual(rd.interp_weight(date(2026, 3, 1), date(2026, 1, 1), 100.0, recs), 200.0)
        self.assertEqual(rd.survivors_on(date(2026, 1, 5), 100, [(date(2026, 1, 31), 98)]), 100)

    def test_commands(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as out:
            call_command("evaluate_real_farm_data", out_dir=out, skip_ml=True, stdout=StringIO())
            self.assertIn("No imported real data found", next(Path(out).glob("*.md")).read_text(encoding="utf-8"))
            make_dataset(d)
            call_command("import_farm_data", dir=d, tag="farmA", dry_run=True, stdout=StringIO())
            self.assertEqual(FishBatch.objects.count(), 0)
            with self.assertRaises(CommandError):
                call_command("import_farm_data", dir=d, tag="farmA", owner_email="nobody@x.com", stdout=StringIO())
            call_command("import_farm_data", dir=d, tag="farmA", owner_email="f@x.com", stdout=StringIO())
            call_command("evaluate_real_farm_data", tag="farmA", out_dir=out, skip_ml=True, stdout=StringIO())
            md = sorted(Path(out).glob("real_farm_report_*.md"))[-1].read_text(encoding="utf-8")
            self.assertIn("| A1 | tilapia | 30 | 98.0% |", md)
            self.assertIn("Fewer than 3 batches", md)
            self.assertTrue(list(Path(out).glob("*.tex")))

    def test_write_template(self):
        with tempfile.TemporaryDirectory() as d:
            call_command("import_farm_data", write_template=d, stdout=StringIO())
            self.assertEqual((Path(d) / "feed.csv").read_text(encoding="utf-8").strip(), "batch_ref,date,feed_kg")
            self.assertTrue((Path(d) / "README.md").exists())
