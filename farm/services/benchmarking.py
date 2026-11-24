"""
─────────────────────────────────────────────────────────────────────────────
Performance Benchmarking Service for AquaSmart (Ultimate Merged Version)
================================================

Metrics collected:
  1. Response Time     — view execution time (ms)
  2. Database Queries  — count + total query time per request
  3. Memory Usage      — RSS memory before/after operations (MB)
  4. CPU Usage         — process CPU % during operations (via background thread)
  5. ML Prediction Time — time taken for ML inference (ms)
  6. Feed Calculation Time — time for smart feed calculation (ms)
  7. Alert Generation Time — time for water alert checks (ms)
  8. API Throughput    — requests per second (simulated)

CHANGES vs. the previous version (peer-review revision)
-------------------------------------------------------
* DB query counts are now MEASURED for every operation with Django's
  ``CaptureQueriesContext`` (previously ml/feed/alert were hard-coded to 0).
* ``alert_generation`` is benchmarked on a NORMAL reading (no alert -> pure
  threshold comparison, 0 queries is the correct result) and on an ABNORMAL
  reading (alerts are created, inside a rolled-back transaction, email
  stubbed), so the timed code path is actually executed.
* The ML prediction is split into ``ml_prediction_warm`` (cached model) and
  ``ml_prediction_cold`` (includes training), instead of silently timing only
  the cache hit.
* The CPU sampling thread is OFF by default: it competes for the GIL and
  distorts sub-millisecond timings.
* Per-operation statistics (mean, std, 95 % CI, median, P95, P99) are
  provided by ``BenchmarkSuite.per_operation``; the old pooled ``summary``
  mixes unrelated operations and should not be quoted.
"""

from __future__ import annotations

import functools
import gc
import logging
import math
import platform
import statistics
import threading
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Callable, Optional

import psutil

logger = logging.getLogger(__name__)


# ── Data Classes ──────────────────────────────────────────────────────────────

@dataclass
class BenchmarkResult:
    """Single benchmark measurement result."""
    operation:        str
    elapsed_ms:       float
    memory_before_mb: float
    memory_after_mb:  float
    memory_delta_mb:  float
    cpu_percent:      float
    db_query_count:   int
    db_query_time_ms: float
    timestamp:        str
    success:          bool
    error:            Optional[str] = None
    extra:            dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class BenchmarkSuite:
    """Collection of benchmark results for a full test run."""
    suite_name:  str
    started_at:  str
    finished_at: str
    results:     list[BenchmarkResult]
    system_info: dict

    @property
    def per_operation(self) -> dict[str, dict]:
        """Per-operation statistics over the successful runs (use THIS in the paper)."""
        by_op: dict[str, list[BenchmarkResult]] = {}
        for r in self.results:
            by_op.setdefault(r.operation, []).append(r)
        out: dict[str, dict] = {}
        for op, rs in by_op.items():
            ok = [r for r in rs if r.success]
            times = [r.elapsed_ms for r in ok]
            n = len(times)
            sd = statistics.stdev(times) if n > 1 else 0.0
            out[op] = {
                "n_runs": len(rs),
                "n_success": n,
                "mean_ms": round(statistics.mean(times), 3) if times else 0.0,
                "std_ms": round(sd, 3),
                "ci95_half_width_ms": round(_t_crit(n) * sd / math.sqrt(n), 3) if n > 1 else 0.0,
                "median_ms": round(statistics.median(times), 3) if times else 0.0,
                "min_ms": round(min(times), 3) if times else 0.0,
                "max_ms": round(max(times), 3) if times else 0.0,
                "p95_ms": round(_percentile(times, 95), 3) if times else 0.0,
                "p99_ms": round(_percentile(times, 99), 3) if times else 0.0,
                "avg_db_queries": round(statistics.mean(r.db_query_count for r in ok), 2) if ok else 0.0,
                "avg_db_time_ms": round(statistics.mean(r.db_query_time_ms for r in ok), 3) if ok else 0.0,
                "avg_memory_delta_mb": round(statistics.mean(r.memory_delta_mb for r in ok), 3) if ok else 0.0,
                "first_error": next((r.error for r in rs if not r.success), None),
            }
        return out

    @property
    def summary(self) -> dict:
        """Pooled over ALL operations (kept for backwards compatibility; not meaningful to quote)."""
        if not self.results:
            return {}
        times = [r.elapsed_ms for r in self.results if r.success]
        return {
            "total_operations":   len(self.results),
            "successful":         sum(1 for r in self.results if r.success),
            "failed":             sum(1 for r in self.results if not r.success),
            "avg_response_ms":    round(statistics.mean(times), 2) if times else 0,
            "min_response_ms":    round(min(times), 2) if times else 0,
            "max_response_ms":    round(max(times), 2) if times else 0,
            "median_response_ms": round(statistics.median(times), 2) if times else 0,
            "p95_response_ms":    round(_percentile(times, 95), 2) if times else 0,
            "p99_response_ms":    round(_percentile(times, 99), 2) if times else 0,
        }


# ── Helpers ───────────────────────────────────────────────────────────────────

def _t_crit(n: int) -> float:
    """Two-sided 95 % Student-t critical value for n samples (1.96 if scipy is unavailable)."""
    if n < 2:
        return 0.0
    try:
        from scipy.stats import t
        return float(t.ppf(0.975, n - 1))
    except Exception:
        return 1.96


def _percentile(data: list[float], pct: float) -> float:
    """Calculate percentile using standard linear interpolation."""
    if not data:
        return 0.0
    if len(data) == 1:
        return data[0]
    sorted_data = sorted(data)
    n = len(sorted_data)
    k = (pct / 100.0) * (n - 1)
    f = int(k)
    c = f + 1
    if c >= n:
        return sorted_data[-1]
    d = k - f
    return sorted_data[f] + d * (sorted_data[c] - sorted_data[f])


def _remove_outliers_iqr(data: list[float]) -> list[float]:
    """Remove statistical outliers using IQR method for paper accuracy."""
    if len(data) < 4:
        return data
    q1, _q2, q3 = statistics.quantiles(data, n=4)
    iqr = q3 - q1
    lower = q1 - 1.5 * iqr
    upper = q3 + 1.5 * iqr
    return [x for x in data if lower <= x <= upper]


def _get_memory_mb() -> float:
    """Current process RSS memory in MB."""
    try:
        return psutil.Process().memory_info().rss / (1024 * 1024)
    except Exception:
        return 0.0


def _pkg_version(name: str) -> str:
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return "n/a"


def _cpu_model() -> str:
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            for line in f:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor() or platform.machine() or "unknown"


def _get_system_info() -> dict:
    """Hardware/software configuration for the paper's experimental-setup section."""
    try:
        proc = psutil.Process()
        vm   = psutil.virtual_memory()
        try:
            from django.db import connection
            db_vendor = connection.vendor
        except Exception:
            db_vendor = "n/a"
        return {
            "cpu_model":          _cpu_model(),
            "cpu_cores_logical":  psutil.cpu_count(logical=True),
            "cpu_cores_physical": psutil.cpu_count(logical=False),
            "cpu_freq_mhz":       round(psutil.cpu_freq().current, 0) if psutil.cpu_freq() else None,
            "gpu":                "none used (all models run on CPU)",
            "total_ram_gb":       round(vm.total / (1024 ** 3), 2),
            "available_ram_gb":   round(vm.available / (1024 ** 3), 2),
            "ram_usage_pct":      vm.percent,
            "python_process_mb":  round(proc.memory_info().rss / (1024 * 1024), 2),
            "platform":           f"{platform.system()} ({platform.release()})",
            "python_version":     platform.python_version(),
            "django_version":     _pkg_version("django"),
            "scikit_learn_version": _pkg_version("scikit-learn"),
            "numpy_version":      _pkg_version("numpy"),
            "db_backend":         db_vendor,
            "benchmark_at":       datetime.now().isoformat(),
        }
    except Exception:
        return {}


def _capture_db_stats() -> tuple[int, float]:
    """Safely capture actual DB query count and total time from Django connection."""
    try:
        from django.db import connection
        queries = connection.queries
        db_count = len(queries)
        # Safely handle missing or None time values
        db_time_ms = round(sum(float(q.get("time") or 0) for q in queries) * 1000, 3)
        return db_count, db_time_ms
    except Exception:
        return 0, 0.0


# ── CPU Monitor (Background Thread) ──────────────────────────────────────────

class _CPUMonitor:
    """
    Background thread that samples CPU usage during operation.
    Avoids the 100ms blocking delay of psutil.cpu_percent(interval=x).
    """
    def __init__(self, interval: float = 0.01):
        self.interval = interval
        self._cpu_values: list[float] = []
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def _sample_loop(self):
        proc = psutil.Process()
        proc.cpu_percent(interval=None)  # Initialize counter
        while self._running:
            try:
                self._cpu_values.append(proc.cpu_percent(interval=self.interval))
            except Exception:
                break

    def start(self):
        self._running = True
        self._cpu_values = []
        self._thread = threading.Thread(target=self._sample_loop, daemon=True)
        self._thread.start()
        time.sleep(self.interval * 2)  # Let first sample complete

    def stop(self) -> float:
        self._running = False
        if self._thread:
            self._thread.join(timeout=0.2)
        return round(max(self._cpu_values), 2) if self._cpu_values else 0.0


# ── Core Timer Context Manager ────────────────────────────────────────────────

class BenchmarkTimer:
    """Context manager for timing any code block with GC-aware memory delta."""
    def __init__(self, operation: str, monitor_cpu: bool = False):
        self.operation     = operation
        self.elapsed_ms    = 0.0
        self.memory_before = 0.0
        self.memory_after  = 0.0
        self.memory_delta  = 0.0
        self.cpu_percent   = 0.0
        self._start        = 0.0
        self._monitor_cpu  = monitor_cpu
        self._cpu_monitor: Optional[_CPUMonitor] = None

    def __enter__(self):
        gc.collect()  # Clean before measurement
        self.memory_before = _get_memory_mb()
        if self._monitor_cpu:
            self._cpu_monitor = _CPUMonitor(interval=0.01)
            self._cpu_monitor.start()
        self._start = time.perf_counter()
        return self

    def __exit__(self, *args):
        self.elapsed_ms = round((time.perf_counter() - self._start) * 1000, 3)
        if self._cpu_monitor:
            self.cpu_percent = self._cpu_monitor.stop()
        gc.collect()  # Force GC after to measure true deallocation
        self.memory_after = _get_memory_mb()
        self.memory_delta = round(self.memory_after - self.memory_before, 3)


# ── View Decorator ────────────────────────────────────────────────────────────

def benchmark_view(view_func: Callable) -> Callable:
    """
    Thread-safe decorator that measures view performance.
    Uses connection.force_debug_cursor instead of global DEBUG flag.
    """
    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        from django.db import connection

        # Thread-safe query logging (no global state mutation)
        cursor_was_debug = getattr(connection, 'force_debug_cursor', False)
        connection.force_debug_cursor = True
        connection.queries_log.clear() if hasattr(connection, 'queries_log') else None

        mem_before = _get_memory_mb()
        start_time = time.perf_counter()

        try:
            response = view_func(request, *args, **kwargs)
            success  = True
            error    = None
        except Exception as exc:
            success  = False
            error    = str(exc)[:500]  # Truncate to prevent DB bloat
            raise
        finally:
            elapsed_ms = round((time.perf_counter() - start_time) * 1000, 3)
            
            # Restore state safely
            connection.force_debug_cursor = cursor_was_debug
            db_count, db_time_ms = _capture_db_stats()
            mem_after = _get_memory_mb()

            try:
                _save_performance_log(
                    endpoint=view_func.__name__,
                    method=request.method,
                    elapsed_ms=elapsed_ms,
                    memory_before_mb=round(mem_before, 2),
                    memory_after_mb=round(mem_after, 2),
                    db_query_count=db_count,
                    db_query_time_ms=db_time_ms,
                    success=success,
                    error=error or "",
                )
            except Exception as e:
                logger.warning(f"[Benchmark] Failed to save log: {e}")

        return response
    return wrapper


def _save_performance_log(**kwargs):
    try:
        from ..models import PerformanceLog
        PerformanceLog.objects.create(**kwargs)
    except Exception as e:
        logger.debug(f"[Benchmark] DB save skipped: {e}")


# ── Core measurement routine ──────────────────────────────────────────────────

def _run_measured(
    operation: str,
    func: Callable[[], Any],
    *,
    monitor_cpu: bool = False,
    context_factory: Optional[Callable[[], Any]] = None,
    extra_from_result: Optional[Callable[[Any], dict]] = None,
) -> BenchmarkResult:
    """
    Time ``func`` once and collect memory, CPU and DB-query statistics.

    * Queries are counted with ``CaptureQueriesContext`` (real count, not a constant).
    * ``context_factory`` (optional) returns a context manager entered BEFORE and
      exited AFTER the timed region — used for set-up / rolled-back transactions
      that must not be part of the measurement.
    * The timer wraps only ``func()``.
    """
    from contextlib import nullcontext
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    success, error, extra = True, None, {}
    cpu_monitor = _CPUMonitor(interval=0.01) if monitor_cpu else None

    with (context_factory() if context_factory else nullcontext()):
        gc.collect()
        mem_before = _get_memory_mb()
        if cpu_monitor:
            cpu_monitor.start()
        with CaptureQueriesContext(connection) as ctx:
            start = time.perf_counter()
            try:
                result = func()
                if extra_from_result:
                    extra = extra_from_result(result)
            except Exception as exc:
                success, error = False, str(exc)[:500]
            elapsed_ms = round((time.perf_counter() - start) * 1000, 3)
        cpu_percent = cpu_monitor.stop() if cpu_monitor else 0.0
        gc.collect()
        mem_after = _get_memory_mb()

    queries = ctx.captured_queries
    db_time_ms = round(sum(float(q.get("time") or 0) for q in queries) * 1000, 3)
    return BenchmarkResult(
        operation=operation, elapsed_ms=elapsed_ms,
        memory_before_mb=round(mem_before, 2), memory_after_mb=round(mem_after, 2),
        memory_delta_mb=round(mem_after - mem_before, 2), cpu_percent=cpu_percent,
        db_query_count=len(queries), db_query_time_ms=db_time_ms,
        timestamp=datetime.now().isoformat(), success=success, error=error, extra=extra,
    )


# ── Operation Benchmarkers ────────────────────────────────────────────────────

def benchmark_ml_prediction(batch, cold: bool = False, monitor_cpu: bool = False) -> BenchmarkResult:
    """
    ML growth prediction for one batch.
    cold=False: model is served from the in-process cache (production steady state).
    cold=True : the cache is invalidated first, so training + CV are INCLUDED.
    """
    from .ml_prediction import MLGrowthPredictor, ml_predict_batch_growth

    def _prepare():
        from contextlib import contextmanager

        @contextmanager
        def _ctx():
            if cold:
                MLGrowthPredictor._cached_model = None
                MLGrowthPredictor._cache_expiry = 0.0
            yield
        return _ctx()

    return _run_measured(
        "ml_prediction_cold" if cold else "ml_prediction_warm",
        lambda: ml_predict_batch_growth(batch),
        monitor_cpu=monitor_cpu,
        context_factory=_prepare,
        extra_from_result=lambda r: {
            "model_used": r.get("model_used", "") if isinstance(r, dict) else "",
            "r2_score": r.get("r2_score", 0) if isinstance(r, dict) else 0,
            "training_samples_real": r.get("training_samples_real", 0) if isinstance(r, dict) else 0,
        },
    )


def benchmark_feed_calculation(batch, monitor_cpu: bool = False) -> BenchmarkResult:
    """Smart feed calculation (FeedingProfiles are served from the Django cache after the first call)."""
    from .feed_calculator import smart_feed_kg_for_batch
    return _run_measured(
        "feed_calculation", lambda: smart_feed_kg_for_batch(batch),
        monitor_cpu=monitor_cpu,
        extra_from_result=lambda r: {"feed_kg": float(r) if r is not None else 0},
    )


def _alert_probe_record(pond, abnormal: bool):
    """UNSAVED WeatherRecord used as input for the alert benchmark (no DB write)."""
    from django.utils import timezone
    from ..models import WeatherRecord
    temp, do, ph = (35.0, 3.0, 5.5) if abnormal else (28.0, 6.5, 7.5)
    return WeatherRecord(pond=pond, timestamp=timezone.now(), water_temp_c=temp,
                         dissolved_oxygen_mg_l=do, ph=ph, rainfall_mm=0, source="sensor")


def benchmark_alert_generation(weather_record, abnormal: bool | None = None,
                               monitor_cpu: bool = False) -> BenchmarkResult:
    """
    Water-quality alert generation.

    Normal reading   -> no condition fires; the correct DB-query count is 0 and the
                        time is a pure threshold comparison.
    Abnormal reading -> alerts are created and the e-mail body is built. The run is
                        wrapped in a transaction that is rolled back, existing
                        unresolved alerts of the pond are removed inside it (so the
                        'create' path is really exercised) and ``send_email_notification``
                        is stubbed: SMTP I/O is NOT included. In production that
                        send is synchronous inside the API POST request.
    """
    import importlib
    from contextlib import contextmanager
    from unittest import mock

    alerts_mod = importlib.import_module("farm.services.generate_water_alerts")
    if abnormal is None:                     # backwards compatible: use the record as given
        label, record, pond = "alert_generation", weather_record, None
    else:
        pond = weather_record.pond
        record = _alert_probe_record(pond, abnormal)
        label = "alert_generation_abnormal" if abnormal else "alert_generation_normal"

    @contextmanager
    def _rolled_back():
        from django.db import transaction
        from ..models import FarmAlert
        with transaction.atomic():
            if pond is not None:
                FarmAlert.objects.filter(pond=pond, resolved=False).delete()
            try:
                yield
            finally:
                transaction.set_rollback(True)

    def _call():
        with mock.patch.object(alerts_mod, "send_email_notification") as mail:
            alerts_mod.generate_water_alerts(record)
        return mail.call_count

    return _run_measured(
        label, _call, monitor_cpu=monitor_cpu,
        context_factory=_rolled_back if pond is not None else None,
        extra_from_result=lambda n_mails: {"emails_stubbed": n_mails},
    )


# ── Full Benchmark Suite ──────────────────────────────────────────────────────

def run_full_benchmark(n_iterations: int = 10, warmup: int = 2,
                       cold_iterations: int = 5, monitor_cpu: bool = False) -> BenchmarkSuite:
    """
    Run the complete benchmark suite. Warm-up iterations are executed first and
    discarded. ``cold_iterations`` (default 5) bounds the number of cold-start ML
    runs because each one retrains the models.
    """
    from ..models import FishBatch, WeatherRecord, Pond

    started_at = datetime.now().isoformat()
    all_results: list[BenchmarkResult] = []
    system_info = _get_system_info()

    batch = FishBatch.objects.select_related("pond").first()
    weather_record = WeatherRecord.objects.select_related("pond").first()
    alert_pond = (weather_record.pond if weather_record
                  else (batch.pond if batch and batch.pond else Pond.objects.first()))

    if not batch:
        logger.warning("[Benchmark] No FishBatch found")

    def _collect(label: str, fn: Callable[[], BenchmarkResult], n: int, n_warm: int):
        logger.info(f"[Benchmark] {label}: {n_warm} warmup + {n} measured")
        for _ in range(n_warm):
            fn()
        for i in range(n):
            r = fn()
            r.extra["iteration"] = i + 1
            all_results.append(r)

    if batch:
        _collect("ML prediction (warm)", lambda: benchmark_ml_prediction(batch, cold=False, monitor_cpu=monitor_cpu),
                 n_iterations, warmup)
        _collect("ML prediction (cold, includes training)",
                 lambda: benchmark_ml_prediction(batch, cold=True, monitor_cpu=monitor_cpu),
                 cold_iterations, 0)
        _collect("Feed calculation", lambda: benchmark_feed_calculation(batch, monitor_cpu=monitor_cpu),
                 n_iterations, warmup)

    if alert_pond:
        probe = type("P", (), {"pond": alert_pond})()      # only .pond is read
        for abnormal in (False, True):
            _collect(f"Alert generation ({'abnormal' if abnormal else 'normal'})",
                     lambda ab=abnormal: benchmark_alert_generation(probe, abnormal=ab, monitor_cpu=monitor_cpu),
                     n_iterations, warmup)

    _collect("DB queries", lambda: _benchmark_db_queries(monitor_cpu), n_iterations, warmup)
    _collect("API serialization", lambda: _benchmark_api_serialization(batch, monitor_cpu), n_iterations, warmup)

    finished_at = datetime.now().isoformat()
    suite = BenchmarkSuite(
        suite_name="AquaSmart Full Performance Benchmark",
        started_at=started_at, finished_at=finished_at,
        results=all_results, system_info=system_info,
    )
    _save_benchmark_suite(suite)
    return suite


def _benchmark_db_queries(monitor_cpu: bool = False) -> BenchmarkResult:
    """Typical dashboard query pattern, with forced evaluation of every queryset."""
    from ..models import FishBatch, GrowthRecord, FeedLog, WeatherRecord

    def _work():
        batches = list(FishBatch.objects.select_related("pond").prefetch_related("growth_records", "feed_logs").all()[:20])
        for b in batches:
            _ = b.latest_biomass_kg
        list(WeatherRecord.objects.order_by("-timestamp")[:14])
        list(GrowthRecord.objects.order_by("-date")[:50])
        list(FeedLog.objects.order_by("-date")[:14])
        return len(batches)

    return _run_measured("db_queries", _work, monitor_cpu=monitor_cpu,
                         extra_from_result=lambda n: {"batches_loaded": n})


def _benchmark_api_serialization(batch, monitor_cpu: bool = False) -> BenchmarkResult:
    """DRF serializer performance with forced evaluation."""
    def _work():
        from ..serializers import FishBatchSerializer, GrowthRecordSerializer
        from ..models import FishBatch, GrowthRecord
        batches = list(FishBatch.objects.select_related("pond").all()[:10])
        data1 = FishBatchSerializer(batches, many=True).data
        records = list(GrowthRecord.objects.order_by("-date")[:20])
        data2 = GrowthRecordSerializer(records, many=True).data
        return len(data1), len(data2)

    return _run_measured("api_serialization", _work, monitor_cpu=monitor_cpu,
                         extra_from_result=lambda r: {"batches_serialized": r[0], "records_serialized": r[1]})


def _save_benchmark_suite(suite: BenchmarkSuite):
    """Save full benchmark suite results with outlier-aware statistics."""
    try:
        from ..models import BenchmarkRun

        by_operation: dict[str, list[float]] = {}
        for r in suite.results:
            by_operation.setdefault(r.operation, []).append(r.elapsed_ms)

        aggregated = {}
        for op, times in by_operation.items():
            times_clean = _remove_outliers_iqr(times)
            aggregated[op] = {
                "count": len(times),
                "avg_ms": round(statistics.mean(times), 2),
                "min_ms": round(min(times), 2),
                "max_ms": round(max(times), 2),
                "median_ms": round(statistics.median(times), 2),
                "p95_ms": round(_percentile(times, 95), 2),
                "p99_ms": round(_percentile(times, 99), 2),
                "std_dev": round(statistics.stdev(times) if len(times) > 1 else 0, 2),
                # Clean stats (outliers removed)
                "avg_ms_clean": round(statistics.mean(times_clean), 2) if times_clean else 0,
                "std_dev_clean": round(statistics.stdev(times_clean) if len(times_clean) > 1 else 0, 2),
                "outliers_removed": len(times) - len(times_clean),
            }

        BenchmarkRun.objects.create(
            suite_name=suite.suite_name,
            started_at=suite.started_at,
            finished_at=suite.finished_at,
            total_operations=len(suite.results),
            aggregated_results=aggregated,
            system_info=suite.system_info,
            summary=suite.summary,
        )
    except Exception as e:
        logger.warning(f"[Benchmark] Failed to save suite: {e}")


# ── Statistics Helper for Paper Tables ───────────────────────────────────────

def get_benchmark_stats_for_paper() -> dict[str, Any]:
    """Compute statistics for the research paper using DB-level accurate math."""
    try:
        from ..models import PerformanceLog, BenchmarkRun
        from django.db.models import Avg, Min, Max, Count, F

        logs = PerformanceLog.objects.all()
        if not logs.exists():
            return {"no_data": True}

        # Per-endpoint stats (using F() for true DB-level delta calculation)
        endpoint_stats = (
            logs.values("endpoint")
            .annotate(
                count=Count("id"),
                avg_ms=Avg("elapsed_ms"),
                min_ms=Min("elapsed_ms"),
                max_ms=Max("elapsed_ms"),
                avg_db_queries=Avg("db_query_count"),
                avg_memory_delta=Avg(F("memory_after_mb") - F("memory_before_mb")),
            )
            .order_by("-avg_ms")
        )

        recent_runs = BenchmarkRun.objects.order_by("-created_at")[:5]
        
        all_times = list(logs.values_list("elapsed_ms", flat=True))
        all_times_clean = _remove_outliers_iqr(all_times)
        
        overall = {
            "total_requests_logged": len(all_times),
            "overall_avg_ms": round(statistics.mean(all_times), 2) if all_times else 0,
            "overall_avg_ms_clean": round(statistics.mean(all_times_clean), 2) if all_times_clean else 0,
            "overall_p95_ms": round(_percentile(all_times, 95), 2) if all_times else 0,
            "overall_p99_ms": round(_percentile(all_times, 99), 2) if all_times else 0,
            "outliers_count": len(all_times) - len(all_times_clean),
        }

        return {
            "no_data": False,
            "endpoint_stats": list(endpoint_stats),
            "recent_runs": recent_runs,
            "overall": overall,
            "system_info": _get_system_info(),
        }

    except Exception as e:
        logger.error(f"[Benchmark] Stats error: {e}")
        return {"no_data": True, "error": str(e)}