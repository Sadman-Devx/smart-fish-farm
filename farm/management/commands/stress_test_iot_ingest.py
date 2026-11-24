"""
farm/management/commands/stress_test_iot_ingest.py
─────────────────────────────────────────────────────────────────────────────
Load test of the sensor ingestion endpoint POST /api/weather-records/ for the
reviewer's Minor #1 (behaviour under many sensors; alerts + e-mail in the
request).

It runs the SAME requests twice and compares:
    sync   alerts generated inside the request (ALERTS_ASYNC=False)
    async  alerts handed to Celery after commit (ALERTS_ASYNC=True)

What is real and what is simulated — state this in the paper:
  * requests go through the full Django stack in-process (django test Client),
    with N worker threads and real database writes. This is NOT a network load
    test and does not include gunicorn / reverse-proxy overhead;
  * SMTP is simulated by a sleep of --smtp-latency-ms (default 300) unless
    --real-email is given; the e-mail cost is therefore a stated assumption;
  * async without --live-broker stubs the enqueue call (cost of a Redis publish
    is NOT measured); with --live-broker the real broker is used (Redis must be
    running). Worker-side processing is run afterwards and verified, but its
    time is reported separately, not as request latency;
  * every abnormal reading first resolves the pond's open alerts, so each one
    creates a new alert + e-mail (worst case; normally alerts are de-duplicated).

Run it on YOUR PostgreSQL machine — sandbox numbers are not quotable.
Test data (user "stress_*", ponds "STRESS-*") is deleted at the end.

    python manage.py stress_test_iot_ingest --requests 600 --threads 16 --ponds 20
"""
from __future__ import annotations

import csv
import json
import math
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection, connections
from django.test import Client, override_settings
from django.utils import timezone


def percentile(sorted_vals, q):
    """Linear-interpolated percentile (q in 0..100); NaN for empty input."""
    if not sorted_vals:
        return float("nan")
    k = (len(sorted_vals) - 1) * q / 100
    lo, hi = math.floor(k), math.ceil(k)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def summarise(latencies_ms, errors, wall_s):
    v = sorted(latencies_ms)
    n = len(v) + errors
    return {"requests": n, "errors": errors, "error_rate": errors / n if n else 0.0,
            "wall_s": wall_s, "throughput_rps": len(v) / wall_s if wall_s > 0 else 0.0,
            "mean_ms": sum(v) / len(v) if v else float("nan"),
            "p50_ms": percentile(v, 50), "p95_ms": percentile(v, 95),
            "p99_ms": percentile(v, 99), "max_ms": v[-1] if v else float("nan")}


def make_plan(n_requests, n_ponds, abnormal_frac, seed):
    """Deterministic list of (pond_index, abnormal) pairs."""
    rng = random.Random(seed)
    return [(i % n_ponds, rng.random() < abnormal_frac) for i in range(n_requests)]


def payload(pond_id, abnormal, i):
    return {"pond": pond_id, "water_temp_c": "35.5" if abnormal else "28.0",
            "dissolved_oxygen_mg_l": "3.20" if abnormal else "6.50",
            "ph": "7.40", "rainfall_mm": "0", "source": "sensor",
            "timestamp": timezone.now().isoformat()}


class Command(BaseCommand):
    help = "Stress-test POST /api/weather-records/ with sync vs. async (Celery) alert generation."

    def add_arguments(self, p):
        p.add_argument("--requests", type=int, default=300)
        p.add_argument("--threads", type=int, default=8)
        p.add_argument("--ponds", type=int, default=10)
        p.add_argument("--abnormal-frac", type=float, default=0.3)
        p.add_argument("--smtp-latency-ms", type=float, default=300.0)
        p.add_argument("--real-email", action="store_true")
        p.add_argument("--live-broker", action="store_true")
        p.add_argument("--modes", default="sync,async")
        p.add_argument("--seed", type=int, default=42)
        p.add_argument("--out-dir")

    # ------------------------------------------------------------------
    def handle(self, *a, **o):
        out = Path(o["out_dir"]) if o["out_dir"] else Path(settings.BASE_DIR) / "research" / "iot_stress_eval" / "results"
        out.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        modes = [m.strip() for m in o["modes"].split(",") if m.strip()]
        results = {}
        for mode in modes:
            self.stdout.write(f"[run] mode={mode} requests={o['requests']} threads={o['threads']}")
            results[mode] = self.run_mode(mode, o)
            r = results[mode]["summary"]
            self.stdout.write(f"  p50 {r['p50_ms']:.1f} ms  p95 {r['p95_ms']:.1f} ms  "
                              f"p99 {r['p99_ms']:.1f} ms  {r['throughput_rps']:.1f} req/s  errors {r['errors']}")
        self.write_report(out, ts, o, results)

    # ------------------------------------------------------------------
    def setup_data(self, n_ponds):
        from accounts.models import User
        from farm.models import Pond
        suffix = f"{int(time.time())}"
        user = User.objects.create_user(username=f"stress_{suffix}", email=f"stress_{suffix}@example.invalid",
                                        password="x" * 12)
        ponds = [Pond.objects.create(owner=user, name=f"STRESS-{i}", area_m2=100, max_depth_m=2)
                 for i in range(n_ponds)]
        return user, ponds

    def run_mode(self, mode, o):
        from farm.models import FarmAlert
        user, ponds = self.setup_data(o["ponds"])
        pond_ids = [p.id for p in ponds]
        plan = make_plan(o["requests"], o["ponds"], o["abnormal_frac"], o["seed"])
        emails = {"n": 0}
        lock = threading.Lock()
        queued = []

        def fake_email(subject, message, recipient_email=""):
            with lock:
                emails["n"] += 1
            time.sleep(o["smtp_latency_ms"] / 1000.0)

        def fake_enqueue(record_id):
            with lock:
                queued.append(record_id)

        patches = []
        if not o["real_email"]:
            patches.append(mock.patch("farm.services.generate_water_alerts.send_email_notification", fake_email))
        if mode == "async" and not o["live_broker"]:
            patches.append(mock.patch("farm.services.alert_dispatch._enqueue", fake_enqueue))

        latencies, errors = [], [0]
        local = threading.local()

        def one(idx_item):
            i, (pi, abnormal) = idx_item
            if not hasattr(local, "client"):
                local.client = Client()
                local.client.force_login(user)
            if abnormal:
                FarmAlert.objects.filter(pond_id=pond_ids[pi], resolved=False).update(resolved=True)
            t0 = time.perf_counter()
            try:
                resp = local.client.post("/api/weather-records/", data=json.dumps(payload(pond_ids[pi], abnormal, i)),
                                         content_type="application/json")
                dt = (time.perf_counter() - t0) * 1000
                ok = resp.status_code == 201
            except Exception:
                dt, ok = 0.0, False
            with lock:
                if ok:
                    latencies.append(dt)
                else:
                    errors[0] += 1

        worker_stats = None
        try:
            for pt in patches:
                pt.start()
            with override_settings(ALERTS_ASYNC=(mode == "async"), ALLOWED_HOSTS=["*"]):
                t0 = time.perf_counter()
                items = list(enumerate(plan))
                if o["threads"] <= 1:
                    for it in items:
                        one(it)
                else:
                    with ThreadPoolExecutor(max_workers=o["threads"]) as ex:
                        list(ex.map(one, items))
                    connections.close_all()
                wall = time.perf_counter() - t0

                if mode == "async" and queued:       # worker side, timed separately
                    from farm.tasks import process_water_alerts
                    w0 = time.perf_counter()
                    done = sum(process_water_alerts.apply(args=[rid]).get() == "ok" for rid in queued)
                    worker_stats = {"tasks": len(queued), "ok": done,
                                    "worker_total_s": time.perf_counter() - w0}
            alerts_created = FarmAlert.objects.filter(pond_id__in=pond_ids).count()
        finally:
            for pt in patches:
                try:
                    pt.stop()
                except RuntimeError:
                    pass
            user.delete()           # cascades to ponds, records, alerts
        return {"summary": summarise(latencies, errors[0], wall), "latencies_ms": latencies,
                "emails_sent_or_simulated": emails["n"], "alerts_in_db": alerts_created,
                "abnormal_requests": sum(1 for _, ab in plan if ab), "worker": worker_stats}

    # ------------------------------------------------------------------
    def write_report(self, out, ts, o, results):
        engine = connection.settings_dict["ENGINE"].rsplit(".", 1)[-1]
        md = out / f"iot_stress_report_{ts}.md"
        L = ["# IoT ingestion stress test\n",
             "| Item | Value |\n|---|---|",
             f"| Database | {engine} |",
             f"| Requests / threads / ponds | {o['requests']} / {o['threads']} / {o['ponds']} |",
             f"| Abnormal readings | {100 * o['abnormal_frac']:.0f} % (each creates a new alert + e-mail) |",
             f"| SMTP | {'REAL' if o['real_email'] else 'simulated, ' + str(o['smtp_latency_ms']) + ' ms sleep'} |",
             f"| Celery enqueue (async) | {'real broker' if o['live_broker'] else 'stubbed (publish cost not measured)'} |",
             f"| Seed | {o['seed']} |\n",
             "| Mode | Requests | Errors | Throughput (req/s) | Mean (ms) | p50 | p95 | p99 | Max |",
             "|---|---|---|---|---|---|---|---|---|"]
        for m, r in results.items():
            s = r["summary"]
            L.append(f"| {m} | {s['requests']} | {s['errors']} | {s['throughput_rps']:.1f} | {s['mean_ms']:.1f} | "
                     f"{s['p50_ms']:.1f} | {s['p95_ms']:.1f} | {s['p99_ms']:.1f} | {s['max_ms']:.1f} |")
        L.append("")
        for m, r in results.items():
            L.append(f"- **{m}**: abnormal requests {r['abnormal_requests']}, alerts in DB {r['alerts_in_db']}, "
                     f"e-mails {r['emails_sent_or_simulated']}"
                     + (f", worker: {r['worker']['ok']}/{r['worker']['tasks']} tasks ok in "
                        f"{r['worker']['worker_total_s']:.1f} s (not request latency)" if r["worker"] else ""))
        L += ["", "## Limits", "",
              "- In-process test client, not a network test; no web-server / proxy overhead.",
              "- SMTP latency is an assumption unless `--real-email`; the sync-vs-async gap scales with it.",
              "- Run on the production-like database; SQLite serialises writers and is not representative.",
              "- Errors are non-201 responses or exceptions (e.g. lock timeouts); they are excluded from latency."]
        md.write_text("\n".join(L) + "\n", encoding="utf-8")
        with open(out / f"iot_stress_latencies_{ts}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["mode", "latency_ms"])
            for m, r in results.items():
                w.writerows([[m, f"{x:.3f}"] for x in r["latencies_ms"]])
        (out / f"iot_stress_results_{ts}.json").write_text(
            json.dumps({m: {k: v for k, v in r.items() if k != "latencies_ms"} for m, r in results.items()},
                       indent=2, default=str), encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"[saved] {md}"))
