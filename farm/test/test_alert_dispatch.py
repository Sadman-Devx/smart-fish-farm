import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings

from accounts.models import User
from farm.management.commands import stress_test_iot_ingest as st
from farm.models import FarmAlert, Pond, WeatherRecord
from farm.services.alert_dispatch import dispatch_water_alerts
from farm.tasks import process_water_alerts


class DispatchTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="o", email="o@x.com", password="x")
        self.pond = Pond.objects.create(owner=self.user, name="P", area_m2=10, max_depth_m=2)
        self.bad = WeatherRecord.objects.create(pond=self.pond, water_temp_c=28, dissolved_oxygen_mg_l=3.0, ph=7.5)

    @override_settings(ALERTS_ASYNC=False)
    def test_default_is_inline(self):
        with mock.patch("farm.services.generate_water_alerts.send_email_notification") as mail:
            self.assertEqual(dispatch_water_alerts(self.bad), "inline")
        self.assertTrue(FarmAlert.objects.filter(pond=self.pond, alert_type="low_oxygen").exists())
        self.assertEqual(mail.call_count, 1)

    @override_settings(ALERTS_ASYNC=True)
    def test_async_enqueues_after_commit_and_does_not_run_inline(self):
        with mock.patch("farm.services.alert_dispatch._enqueue") as enq:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(dispatch_water_alerts(self.bad), "queued")
                self.assertEqual(enq.call_count, 0)           # not before commit
            enq.assert_called_once_with(self.bad.pk)
        self.assertFalse(FarmAlert.objects.exists())

    @override_settings(ALERTS_ASYNC=True)
    def test_broker_failure_falls_back_to_inline(self):
        with mock.patch("farm.services.alert_dispatch._enqueue", side_effect=ConnectionError("redis down")), \
             mock.patch("farm.services.generate_water_alerts.send_email_notification"), \
             self.assertLogs("farm.services.alert_dispatch", "ERROR"):
            with self.captureOnCommitCallbacks(execute=True):
                dispatch_water_alerts(self.bad)
        self.assertTrue(FarmAlert.objects.filter(pond=self.pond).exists())

    def test_task_creates_alert_once_and_handles_missing_record(self):
        with mock.patch("farm.services.generate_water_alerts.send_email_notification") as mail:
            self.assertEqual(process_water_alerts.apply(args=[self.bad.pk]).get(), "ok")
            self.assertEqual(process_water_alerts.apply(args=[self.bad.pk]).get(), "ok")   # retry / duplicate
        self.assertEqual(FarmAlert.objects.filter(pond=self.pond, alert_type="low_oxygen").count(), 1)
        self.assertEqual(mail.call_count, 1)
        self.assertEqual(process_water_alerts.apply(args=[999999]).get(), "record-not-found")

    @override_settings(ALERTS_ASYNC=True)
    def test_api_post_returns_201_and_defers_alert(self):
        self.client.force_login(self.user)
        with mock.patch("farm.services.alert_dispatch._enqueue") as enq:
            with self.captureOnCommitCallbacks(execute=True):
                r = self.client.post("/api/weather-records/", data=st.payload(self.pond.id, True, 0),
                                     content_type="application/json")
            self.assertEqual(r.status_code, 201, r.content)
            enq.assert_called_once()
        self.assertFalse(FarmAlert.objects.exists())


class StressHelpersTests(TestCase):
    def test_percentile(self):
        v = [1, 2, 3, 4, 5]
        self.assertEqual(st.percentile(v, 50), 3)
        self.assertEqual(st.percentile(v, 0), 1)
        self.assertEqual(st.percentile(v, 100), 5)
        self.assertAlmostEqual(st.percentile(v, 95), 4.8)
        self.assertTrue(st.percentile([], 50) != st.percentile([], 50))   # NaN

    def test_plan_is_deterministic_and_balanced(self):
        a = st.make_plan(100, 5, 0.3, 42)
        self.assertEqual(a, st.make_plan(100, 5, 0.3, 42))
        self.assertEqual({p for p, _ in a}, set(range(5)))


class StressCommandTests(TransactionTestCase):
    # TransactionTestCase: on_commit hooks must really fire for the async path.
    def test_command_single_thread_end_to_end(self):
        with tempfile.TemporaryDirectory() as out:
            call_command("stress_test_iot_ingest", requests=20, threads=1, ponds=3, abnormal_frac=0.5,
                         smtp_latency_ms=1, out_dir=out, stdout=StringIO())
            md = next(Path(out).glob("iot_stress_report_*.md")).read_text(encoding="utf-8")
            self.assertIn("| sync | 20 | 0 |", md)
            self.assertIn("| async | 20 | 0 |", md)
            self.assertRegex(md, r"worker: (\d+)/\1 tasks ok")
            self.assertNotIn("worker: 0/0", md)
        self.assertFalse(User.objects.filter(username__startswith="stress_").exists())   # cleaned up
        self.assertFalse(Pond.objects.filter(name__startswith="STRESS-").exists())
