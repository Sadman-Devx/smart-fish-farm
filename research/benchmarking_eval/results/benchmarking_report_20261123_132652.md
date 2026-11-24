# Performance Benchmarking Report

**Run date:** 2026-11-23 13:31

**System:** {'cpu_model': 'Intel64 Family 6 Model 142 Stepping 10, GenuineIntel', 'cpu_cores_logical': 8, 'cpu_cores_physical': 4, 'cpu_freq_mhz': 1496.0, 'gpu': 'none used (all models run on CPU)', 'total_ram_gb': 7.85, 'available_ram_gb': 0.78, 'ram_usage_pct': 90.1, 'python_process_mb': 139.89, 'platform': 'Windows (11)', 'python_version': '3.14.5', 'django_version': '5.2', 'scikit_learn_version': '1.8.0', 'numpy_version': '2.4.4', 'db_backend': 'postgresql', 'benchmark_at': '2026-11-23T19:26:52.513580'}

## A. Experimental setup

| Item | Value |
|---|---|
| cpu_model | Intel64 Family 6 Model 142 Stepping 10, GenuineIntel |
| cpu_cores_physical | 4 |
| cpu_cores_logical | 8 |
| cpu_freq_mhz | 1496.0 |
| gpu | none used (all models run on CPU) |
| total_ram_gb | 7.85 |
| platform | Windows (11) |
| python_version | 3.14.5 |
| django_version | 5.2 |
| scikit_learn_version | 1.8.0 |
| numpy_version | 2.4.4 |
| db_backend | postgresql |
| measured iterations / warm-up | 30 / 5 (cold ML: 5, no warm-up) |
| CPU sampling thread | off (avoids distorting sub-ms timings) |
| ML random seed | 42 (see ml_prediction.RANDOM_SEED) |

Timing uses `time.perf_counter()` around the operation only; DB queries are counted with Django `CaptureQueriesContext` (this adds a small logging overhead).

## B. Controlled benchmark — per operation (ms, successful runs)

| Operation | n | Mean ± SD | 95 % CI (±) | Median | P95 | P99 | Min–Max | DB queries (mean) | Mem Δ (MB) |
|---|---|---|---|---|---|---|---|---|---|
| ml_prediction_warm | 30/30 | 11.977 ± 2.259 | 0.844 | 12.221 | 15.713 | 16.421 | 8.134–16.482 | 4 | 0.0 |
| ml_prediction_cold | 5/5 | 8742.513 ± 551.603 | 684.906 | 8765.572 | 9298.362 | 9307.544 | 8071.356–9309.839 | 8 | 1.526 |
| feed_calculation | 0/30 | 0.000 ± 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000–0.000 | 0.0 | 0.0 |
| alert_generation_normal | 30/30 | 0.586 ± 0.816 | 0.305 | 0.416 | 0.692 | 3.669 | 0.271–4.874 | 0 | -0.194 |
| alert_generation_abnormal | 30/30 | 13.129 ± 1.304 | 0.487 | 12.875 | 14.838 | 15.568 | 10.411–15.832 | 8 | -0.005 |
| db_queries | 30/30 | 16.063 ± 1.403 | 0.524 | 15.822 | 18.700 | 18.769 | 12.923–18.785 | 7 | 0.005 |
| api_serialization | 30/30 | 6.865 ± 0.470 | 0.176 | 6.774 | 7.494 | 8.082 | 6.182–8.314 | 3 | -0.003 |

Interpretation notes:

- `ml_prediction_warm` = model served from the 5-minute in-process cache; `ml_prediction_cold` includes training + cross-validation of all candidates.
- `alert_generation_normal`: no threshold is crossed, so 0 queries is correct and the time is a pure comparison. `alert_generation_abnormal`: alerts are created inside a rolled-back transaction with the e-mail send stubbed — **SMTP latency is not included**, although in production the send is synchronous inside the API request.
- Operations differ in nature; a pooled average across them is meaningless and is deliberately not reported.

### Errors

**feed_calculation** (30/30 failed):
```
Error 10061 connecting to localhost:6379. No connection could be made because the target machine actively refused it.
```


## C. Real Production Usage Stats

No `PerformanceLog` entries found — this means the `benchmark_view` decorator (in `farm/services/benchmarking.py`) hasn't been applied to live views yet, or the app hasn't received real traffic. Section B above (controlled benchmark) is the primary evidence for the paper in the meantime. To populate this section: apply `@benchmark_view` to key view functions and let the app run under normal/real usage for a while, then re-run this command.

## Notes for the paper

- Section B gives controlled, reproducible latency figures suitable for a 'Performance Testing' subsection (point #16) — response time, P95/P99 tail latency, and per-operation memory/DB-query cost.
- Section C (if populated) gives real-world evidence of production behavior, strengthening the benchmarking module claim (point #11).
