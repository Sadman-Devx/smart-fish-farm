"""
farm/services/alert_dispatch.py
─────────────────────────────────────────────────────────────────────────────
Single entry point used by the sensor/API/form views after a WeatherRecord is
saved (Minor #1: alert generation + synchronous e-mail inside the POST).

  settings.ALERTS_ASYNC = False (default)  -> run generate_water_alerts() inline
  settings.ALERTS_ASYNC = True             -> enqueue farm.tasks.process_water_alerts
                                              after the DB transaction commits

If enqueueing fails (broker down) the alerts are generated inline, so a safety
alert is never silently lost; the failure is logged.
"""
from __future__ import annotations

import logging

from django.conf import settings
from django.db import transaction

from .generate_water_alerts import generate_water_alerts

logger = logging.getLogger(__name__)


def _enqueue(record_id: int) -> None:
    from farm.tasks import process_water_alerts
    # retry=False: fail fast if the broker is unreachable instead of blocking the request
    process_water_alerts.apply_async(args=[record_id], retry=False)


def dispatch_water_alerts(record) -> str:
    """Return 'inline', 'queued' (scheduled after commit) — used by tests and the stress test."""
    if not getattr(settings, "ALERTS_ASYNC", False):
        generate_water_alerts(record)
        return "inline"

    def _after_commit():
        try:
            _enqueue(record.pk)
        except Exception:
            logger.exception("Could not enqueue water-alert task; generating inline")
            generate_water_alerts(record)

    transaction.on_commit(_after_commit)
    return "queued"
