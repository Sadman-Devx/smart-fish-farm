"""
farm/management/commands/evaluate_benchmarking.py
─────────────────────────────────────────────────────────────────────────────
Runs the existing benchmarking service (farm/services/benchmarking.py) and
saves a paper-ready report — supervisor feedback points #11 (Benchmarking
module evaluation results) and #16 (Performance testing: response time,
API latency, resource utilization).

Two data sources, both already built into the app:
  1. run_full_benchmark() — a CONTROLLED synthetic benchmark: runs ML
     prediction, feed calculation, alert generation, DB queries, and API
     serialization n_iterations times each (with warmup) and reports
     response-time percentiles. Needs at least one real FishBatch and one
     WeatherRecord in the DB to exercise those code paths meaningfully.
  2. get_benchmark_stats_for_paper() — REAL production usage stats, but
     only populated if farm/services/benchmarking.py's `benchmark_view`
     decorator has actually been applied to live views and has received
     real traffic. If unused, this returns {"no_data": True} and the
     report notes that clearly rather than fabricating numbers.

USAGE
-----
    python manage.py evaluate_benchmarking
    python manage.py evaluate_benchmarking --iterations 20 --warmup 3
"""
from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from farm.models import FishBatch, WeatherRecord
from farm.services.benchmarking import run_full_benchmark, get_benchmark_stats_for_paper


class Command(BaseCommand):
    help = "Run the performance benchmarking suite and save a paper-ready report."

    def add_arguments(self, parser):
        parser.add_argument("--iterations", type=int, default=15)
        parser.add_argument("--warmup", type=int, default=3)
        parser.add_argument("--cold-iterations", type=int, default=5,
                            help="Cold-start ML runs (each retrains the models, so keep small).")
        parser.add_argument("--cpu", action="store_true",
                            help="Also sample CPU%% in a background thread (distorts sub-ms timings; off by default).")
        parser.add_argument("--out-dir", type=str, default=None)

    def handle(self, *args, **opts):
        out_dir = Path(opts["out_dir"]) if opts["out_dir"] else (
            Path(settings.BASE_DIR) / "research" / "benchmarking_eval" / "results"
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        ts = timezone.now().strftime("%Y%m%d_%H%M%S")

        has_batch = FishBatch.objects.exists()
        has_weather = WeatherRecord.objects.exists()
        if not has_batch:
            self.stdout.write(self.style.WARNING(
                "No FishBatch in DB — ML prediction and feed calculation benchmarks will be skipped."
            ))
        if not has_weather:
            self.stdout.write(self.style.WARNING(
                "No WeatherRecord in DB — alert generation benchmark will be skipped."
            ))

        self.stdout.write(f"[running] Controlled benchmark suite "
                           f"({opts['iterations']} iterations, {opts['warmup']} warmup)...")
        suite = run_full_benchmark(n_iterations=opts["iterations"], warmup=opts["warmup"],
                                   cold_iterations=opts["cold_iterations"], monitor_cpu=opts["cpu"])

        self.stdout.write("[checking] Real production usage stats (get_benchmark_stats_for_paper)...")
        prod_stats = get_benchmark_stats_for_paper()

        report_path = out_dir / f"benchmarking_report_{ts}.md"
        self._write_report(report_path, suite, prod_stats, opts)
        self.stdout.write(self.style.SUCCESS(f"[saved] {report_path}"))
        for op, st in suite.per_operation.items():
            self.stdout.write(f"  {op:28s} {st['mean_ms']:>9.3f} ± {st['std_ms']:<8.3f} ms  "
                              f"(n={st['n_success']}/{st['n_runs']}, queries={st['avg_db_queries']})")

        failures = [r for r in suite.results if not r.success]
        if failures:
            self.stdout.write(self.style.ERROR(f"\n[{len(failures)} failures found] Sample errors:"))
            seen_ops = set()
            for r in failures:
                if r.operation not in seen_ops:
                    seen_ops.add(r.operation)
                    self.stdout.write(self.style.ERROR(f"  [{r.operation}] {r.error}"))

    def _write_report(self, path, suite, prod_stats, opts):
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Performance Benchmarking Report\n\n")
            f.write(f"**Run date:** {timezone.now().strftime('%Y-%m-%d %H:%M')}\n\n")
            f.write(f"**System:** {suite.system_info}\n\n")

            f.write("## A. Experimental setup\n\n")
            si = suite.system_info or {}
            f.write("| Item | Value |\n|---|---|\n")
            for k in ("cpu_model", "cpu_cores_physical", "cpu_cores_logical", "cpu_freq_mhz", "gpu",
                      "total_ram_gb", "platform", "python_version", "django_version",
                      "scikit_learn_version", "numpy_version", "db_backend"):
                f.write(f"| {k} | {si.get(k, 'n/a')} |\n")
            f.write(f"| measured iterations / warm-up | {opts['iterations']} / {opts['warmup']} "
                    f"(cold ML: {opts['cold_iterations']}, no warm-up) |\n")
            f.write(f"| CPU sampling thread | {'on' if opts['cpu'] else 'off (avoids distorting sub-ms timings)'} |\n")
            f.write("| ML random seed | 42 (see ml_prediction.RANDOM_SEED) |\n\n")
            f.write("Timing uses `time.perf_counter()` around the operation only; DB queries are counted with "
                    "Django `CaptureQueriesContext` (this adds a small logging overhead).\n\n")

            f.write("## B. Controlled benchmark — per operation (ms, successful runs)\n\n")
            per_op = suite.per_operation
            if not per_op:
                f.write("No results collected — add at least one FishBatch / Pond and re-run.\n\n")
            else:
                f.write("| Operation | n | Mean ± SD | 95 % CI (±) | Median | P95 | P99 | Min–Max | DB queries (mean) | Mem Δ (MB) |\n"
                        "|---|---|---|---|---|---|---|---|---|---|\n")
                for op, st in per_op.items():
                    f.write(f"| {op} | {st['n_success']}/{st['n_runs']} | {st['mean_ms']:.3f} ± {st['std_ms']:.3f} | "
                            f"{st['ci95_half_width_ms']:.3f} | {st['median_ms']:.3f} | {st['p95_ms']:.3f} | "
                            f"{st['p99_ms']:.3f} | {st['min_ms']:.3f}–{st['max_ms']:.3f} | "
                            f"{st['avg_db_queries']} | {st['avg_memory_delta_mb']} |\n")
                f.write("\nInterpretation notes:\n\n"
                        "- `ml_prediction_warm` = model served from the 5-minute in-process cache; "
                        "`ml_prediction_cold` includes training + cross-validation of all candidates.\n"
                        "- `alert_generation_normal`: no threshold is crossed, so 0 queries is correct and the "
                        "time is a pure comparison. `alert_generation_abnormal`: alerts are created inside a "
                        "rolled-back transaction with the e-mail send stubbed — **SMTP latency is not "
                        "included**, although in production the send is synchronous inside the API request.\n"
                        "- Operations differ in nature; a pooled average across them is meaningless and is "
                        "deliberately not reported.\n\n")
                failed = {op: st for op, st in per_op.items() if st["first_error"]}
                if failed:
                    f.write("### Errors\n\n")
                    for op, st in failed.items():
                        f.write(f"**{op}** ({st['n_runs'] - st['n_success']}/{st['n_runs']} failed):\n```\n{st['first_error']}\n```\n\n")

            f.write("\n## C. Real Production Usage Stats\n\n")
            if prod_stats.get("no_data"):
                f.write("No `PerformanceLog` entries found — this means the `benchmark_view` "
                        "decorator (in `farm/services/benchmarking.py`) hasn't been applied to "
                        "live views yet, or the app hasn't received real traffic. Section "
                        "B above (controlled benchmark) is the primary evidence for the paper in "
                        "the meantime. To populate this section: apply `@benchmark_view` to key "
                        "view functions and let the app run under normal/real usage for a "
                        "while, then re-run this command.\n\n")
            else:
                f.write("```\n")
                for k, v in prod_stats.items():
                    f.write(f"{k}: {v}\n")
                f.write("```\n\n")

            f.write("## Notes for the paper\n\n")
            f.write("- Section B gives controlled, reproducible latency figures suitable for a "
                    "'Performance Testing' subsection (point #16) — response time, P95/P99 "
                    "tail latency, and per-operation memory/DB-query cost.\n")
            f.write("- Section C (if populated) gives real-world evidence of production "
                    "behavior, strengthening the benchmarking module claim (point #11).\n")