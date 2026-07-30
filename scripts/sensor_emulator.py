"""
AquaSmart Virtual IoT Sensor Emulator
======================================
Simulates N concurrent IoT nodes posting water-quality telemetry to the
Django REST Framework endpoint `/api/weather-records/`, for API stress
testing and journal-grade performance benchmarking.

IMPORTANT — matches your actual backend (farm/api_views.py, models.py):
  1. WeatherRecordListAPI uses IsAuthenticatedOrReadOnly -> POST requires
     an authenticated user. Since no custom REST_FRAMEWORK auth classes
     are configured, DRF falls back to SessionAuthentication + BasicAuthentication.
     This script uses HTTP Basic Auth (simplest for a script, no CSRF dance).
  2. perform_create() checks `pond.owner == request.user` -> every pond_id
     you send MUST be a real Pond row owned by the authenticated user.
     A random integer 1-100 will NOT work unless that user actually owns
     100 ponds. This script auto-provisions (or reuses) 100 ponds for you
     via POST /api/ponds/ before the stress test starts.
  3. Serializer field names are: pond, timestamp, water_temp_c,
     dissolved_oxygen_mg_l, ph, rainfall_mm, source. (Not temperature/ph_level/
     dissolved_oxygen as in generic IoT payloads.)
  4. Anomaly thresholds mirror farm/services/generate_water_alerts.py exactly,
     so anomalies you inject will actually fire Celery/email alerts:
       DO  < 4.0   -> critical   | DO  < 5.0        -> warning
       temp > 34.0 -> critical   | temp > 31.0       -> warning | temp < 15 -> warning
       ph < 6.5 or ph > 9.0      -> warning

Run:
    pip install aiohttp requests
    python sensor_emulator.py --username testuser --password testpass123

Requires the Django dev server running at --base-url (default
http://localhost:8000) and a valid user account (create one with
`python manage.py createsuperuser` or your signup flow if you don't have one).
"""

import argparse
import asyncio
import csv
import os
import random
import statistics
import time
from datetime import datetime, timezone

import aiohttp
import requests

# All per-run CSV logs are saved here, one file per run, so you can compare
# multiple stress-test runs later when building graphs for the paper.
RESULTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")


# --------------------------------------------------------------------------- #
# 1. Realistic sensor data generation (Tilapia / Carp pond ranges)
# --------------------------------------------------------------------------- #
def generate_reading(anomaly_probability: float = 0.07) -> tuple[dict, bool]:
    """
    Returns (payload_fields, is_anomaly).
    payload_fields excludes `pond` and `timestamp`, added by the caller.
    """
    is_anomaly = random.random() < anomaly_probability

    if is_anomaly:
        # Pick one dimension to push into critical/warning territory,
        # keep the others normal so alerts are attributable and realistic.
        anomaly_type = random.choice(["low_do", "low_ph", "high_ph", "high_temp", "low_temp"])
        temp = round(random.uniform(26.0, 32.0), 1)
        do = round(random.uniform(5.0, 7.0), 2)
        ph = round(random.uniform(6.5, 8.5), 2)

        if anomaly_type == "low_do":
            do = round(random.uniform(2.0, 3.9), 2)          # triggers critical (<4.0)
        elif anomaly_type == "low_ph":
            ph = round(random.uniform(5.0, 6.4), 2)           # triggers warning (<6.5)
        elif anomaly_type == "high_ph":
            ph = round(random.uniform(9.1, 10.5), 2)          # triggers warning (>9.0)
        elif anomaly_type == "high_temp":
            temp = round(random.uniform(31.1, 36.0), 1)       # warning/critical (>31 / >34)
        elif anomaly_type == "low_temp":
            temp = round(random.uniform(10.0, 14.9), 1)       # triggers warning (<15)
    else:
        temp = round(random.uniform(26.0, 32.0), 1)
        do = round(random.uniform(5.0, 7.0), 2)
        ph = round(random.uniform(6.5, 8.5), 2)

    fields = {
        "water_temp_c": temp,
        "dissolved_oxygen_mg_l": do,
        "ph": ph,
        "rainfall_mm": round(random.uniform(0.0, 4.0), 2) if random.random() < 0.15 else 0,
        "source": "sensor",
    }
    return fields, is_anomaly


# --------------------------------------------------------------------------- #
# 2. Pond provisioning (sync, runs once before the async load test)
# --------------------------------------------------------------------------- #
class AuthConfig:
    """Wraps either (username, password) Basic Auth or a DRF token.
    Token auth is strongly recommended for stress testing: Basic Auth re-runs
    Django's slow password hasher on every single request, which dominates
    latency under load. Token auth is a single fast DB lookup instead."""

    def __init__(self, username=None, password=None, token=None):
        if token:
            self.mode = "token"
            self.token = token
        else:
            self.mode = "basic"
            self.username = username
            self.password = password

    def apply_to_requests_session(self, session: requests.Session):
        if self.mode == "token":
            session.headers["Authorization"] = f"Token {self.token}"
        else:
            session.auth = (self.username, self.password)

    def aiohttp_session_kwargs(self) -> dict:
        if self.mode == "token":
            return {"headers": {"Authorization": f"Token {self.token}"}}
        return {"auth": aiohttp.BasicAuth(self.username, self.password)}


def ensure_ponds(base_url: str, auth: AuthConfig, num_ponds: int) -> list[int]:
    """Fetch the user's existing ponds; create more via the API until
    `num_ponds` are available. Returns a list of pond IDs owned by the user."""
    session = requests.Session()
    auth.apply_to_requests_session(session)

    resp = session.get(f"{base_url}/api/ponds/", timeout=10)
    resp.raise_for_status()
    ponds = resp.json()
    pond_ids = [p["id"] for p in ponds]

    print(f"[setup] Found {len(pond_ids)} existing pond(s) for this user.")

    needed = num_ponds - len(pond_ids)
    for i in range(needed):
        name = f"StressTest-Pond-{len(pond_ids) + i + 1:03d}"
        payload = {
            "name": name,
            "area_m2": round(random.uniform(200, 5000), 2),
            "max_depth_m": round(random.uniform(1.0, 4.0), 2),
        }
        r = session.post(f"{base_url}/api/ponds/", json=payload, timeout=10)
        if r.status_code == 201:
            pond_ids.append(r.json()["id"])
        else:
            print(f"[setup] WARNING: failed to create {name}: {r.status_code} {r.text[:150]}")

    print(f"[setup] Using {len(pond_ids)} pond(s) as virtual IoT nodes.")
    return pond_ids[:num_ponds] if len(pond_ids) >= num_ponds else pond_ids


# --------------------------------------------------------------------------- #
# 3. Concurrent async node workers
# --------------------------------------------------------------------------- #
async def node_worker(session, url, pond_id, interval, end_time, results, results_lock):
    """One virtual IoT node: posts a reading every `interval` seconds until end_time."""
    while time.monotonic() < end_time:
        fields, is_anomaly = generate_reading()
        payload = {
            "pond": pond_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **fields,
        }

        start = time.perf_counter()
        status_code = None
        error = None
        try:
            async with session.post(url, json=payload) as resp:
                status_code = resp.status
                await resp.read()  # drain body so the connection can be reused
        except Exception as exc:  # network errors, timeouts, etc.
            error = str(exc)
        latency_ms = (time.perf_counter() - start) * 1000

        async with results_lock:
            results.append({
                "pond_id": pond_id,
                "status_code": status_code,
                "success": status_code in (200, 201),
                "latency_ms": round(latency_ms, 2),
                "is_anomaly": is_anomaly,
                "error": error,
                "sent_at": payload["timestamp"],
            })

        # Sleep the remainder of the interval (accounts for request time itself)
        await asyncio.sleep(max(0.0, interval - (time.perf_counter() - start)))


async def run_stress_test(base_url, auth, pond_ids, interval, duration, timeout):
    url = f"{base_url}/api/weather-records/"
    results = []
    results_lock = asyncio.Lock()

    connector = aiohttp.TCPConnector(limit=0)  # no artificial connection cap
    client_timeout = aiohttp.ClientTimeout(total=timeout)
    async with aiohttp.ClientSession(
        connector=connector,
        timeout=client_timeout,
        **auth.aiohttp_session_kwargs(),
    ) as session:
        start_time = time.monotonic()
        end_time = start_time + duration

        tasks = [
            asyncio.create_task(node_worker(session, url, pond_id, interval, end_time, results, results_lock))
            for pond_id in pond_ids
        ]
        await asyncio.gather(*tasks)
        total_wall_time = time.monotonic() - start_time

    return results, total_wall_time


# --------------------------------------------------------------------------- #
# 4. Metrics + CSV export (for journal graphs)
# --------------------------------------------------------------------------- #
def report_and_export(results, total_wall_time, csv_path=None):
    total = len(results)
    if total == 0:
        print("No requests were sent.")
        return

    successes = [r for r in results if r["success"]]
    latencies = [r["latency_ms"] for r in results if r["latency_ms"] is not None]
    anomalies_sent = sum(1 for r in results if r["is_anomaly"])
    errors = [r for r in results if r["error"]]

    success_rate = (len(successes) / total) * 100
    avg_latency = statistics.mean(latencies) if latencies else 0
    p95_latency = statistics.quantiles(latencies, n=20)[18] if len(latencies) >= 20 else max(latencies, default=0)
    throughput = total / total_wall_time if total_wall_time > 0 else 0

    print("\n" + "=" * 55)
    print(" STRESS TEST SUMMARY — AquaSmart /api/weather-records/")
    print("=" * 55)
    print(f" Total requests sent      : {total}")
    print(f" Total wall time          : {total_wall_time:.2f} s")
    print(f" Throughput               : {throughput:.2f} req/s")
    print(f" Successful (200/201)     : {len(successes)}")
    print(f" Success rate             : {success_rate:.2f}%")
    print(f" Network/other errors     : {len(errors)}")
    print(f" Avg latency              : {avg_latency:.2f} ms")
    print(f" P95 latency              : {p95_latency:.2f} ms")
    print(f" Min / Max latency        : {min(latencies, default=0):.2f} / {max(latencies, default=0):.2f} ms")
    print(f" Anomaly readings injected: {anomalies_sent} ({anomalies_sent / total * 100:.1f}%)")
    print("=" * 55)

    os.makedirs(RESULTS_DIR, exist_ok=True)
    if csv_path is None:
        run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        csv_path = os.path.join(RESULTS_DIR, f"run_{run_stamp}.csv")

    with open(csv_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)
    print(f"\nPer-request log written to: {csv_path}")
    print("(each run gets its own timestamped file in scripts/results/ —")
    print(" use these to plot latency distribution / success-rate-over-time in your paper)")


# --------------------------------------------------------------------------- #
# 5. Entry point
# --------------------------------------------------------------------------- #
def main():
    parser = argparse.ArgumentParser(description="AquaSmart Virtual IoT Sensor Emulator")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--username", default=None,
                         help="Existing Django user's email (owns the test ponds). "
                              "Ignored if --token is given.")
    parser.add_argument("--password", default=None, help="Ignored if --token is given.")
    parser.add_argument("--token", default=None,
                         help="DRF auth token (recommended for stress testing — see "
                              "`python manage.py drf_create_token <email>`). Much faster "
                              "than --username/--password since it skips password hashing "
                              "on every request.")
    parser.add_argument("--nodes", type=int, default=100, help="Number of concurrent virtual IoT nodes/ponds")
    parser.add_argument("--interval", type=float, default=2.0, help="Seconds between readings per node")
    parser.add_argument("--duration", type=float, default=60.0, help="Total test duration in seconds")
    parser.add_argument("--timeout", type=float, default=10.0, help="Per-request timeout in seconds")
    parser.add_argument("--label", default=None,
                         help="Optional tag for this run's CSV filename, e.g. 'baseline' or 'gunicorn_4w' "
                              "-> results/run_<label>_<timestamp>.csv")
    args = parser.parse_args()

    if not args.token and not (args.username and args.password):
        parser.error("Provide either --token, or both --username and --password.")

    auth = AuthConfig(username=args.username, password=args.password, token=args.token)
    auth_label = "token" if args.token else args.username

    print(f"[setup] Provisioning {args.nodes} pond(s) for user '{auth_label}' (auth mode: {auth.mode})...")
    pond_ids = ensure_ponds(args.base_url, auth, args.nodes)
    if not pond_ids:
        print("[setup] ERROR: No ponds available and none could be created. Aborting.")
        return

    print(f"[run] Starting {len(pond_ids)} virtual nodes, "
          f"1 reading every {args.interval}s, for {args.duration}s...")

    results, total_wall_time = asyncio.run(
        run_stress_test(args.base_url, auth, pond_ids, args.interval, args.duration, args.timeout)
    )


    csv_path = None
    if args.label:
        run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        csv_path = os.path.join(RESULTS_DIR, f"run_{args.label}_{run_stamp}.csv")
    report_and_export(results, total_wall_time, csv_path=csv_path)


if __name__ == "__main__":
    main()