"""
python manage.py import_farm_data --dir DATA_DIR --owner-email you@x.com --tag farmA [--dry-run]
python manage.py import_farm_data --write-template DIR      (empty CSV templates)

See farm/services/farm_data_import.py for the file formats. Nothing is written
if any row has an error. Always run with --dry-run first.
"""
from __future__ import annotations

from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from farm.services.farm_data_import import REQUIRED, import_folder

README = """# Real farm data templates

One folder per farm. UTF-8 CSV, dates as YYYY-MM-DD.

| file | columns | notes |
|---|---|---|
| batches.csv | batch_ref, pond, species, stocking_date, initial_count, initial_avg_weight_g, notes | species: tilapia / catfish / carp / other. `batch_ref` is your own label (e.g. A1) |
| growth.csv | batch_ref, date, avg_weight_g, surviving_count | sample-weighing; >= 2 per batch (stocking weight is already in batches.csv); gaps over 30 days are ignored by the ML evaluation |
| feed.csv | batch_ref, date, feed_kg | ONE row per batch per day (sum the day's feedings) |
| mortality.csv (optional) | batch_ref, date, count, cause | cause: disease / oxygen / temperature / predator / unknown / other |
| water.csv (optional) | pond, timestamp, water_temp_c, dissolved_oxygen_mg_l, ph | timestamp like 2026-03-01T08:00; needed for the feed-model comparison |

Minimum for an FCR number: batches + growth (2+ rows) + feed.
Minimum for the ML real-data evaluation: >= 10 growth-interval rows from >= 2 batches.
Record real measurements only. The importer rejects impossible values but cannot detect invented ones.
"""


class Command(BaseCommand):
    help = "Import real farm CSV data (validated, all-or-nothing, idempotent)."

    def add_arguments(self, p):
        p.add_argument("--dir")
        p.add_argument("--owner-email")
        p.add_argument("--tag", help="short label for this farm, e.g. farmA")
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--write-template", metavar="DIR")

    def handle(self, *a, **o):
        if o["write_template"]:
            d = Path(o["write_template"])
            d.mkdir(parents=True, exist_ok=True)
            for name, cols in REQUIRED.items():
                cols = list(cols) + (["notes"] if name == "batches.csv" else []) + (["cause"] if name == "mortality.csv" else [])
                (d / name).write_text(",".join(cols) + "\n", encoding="utf-8")
            (d / "README.md").write_text(README, encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(f"[saved] templates in {d}"))
            return
        if not (o["dir"] and o["tag"]):
            raise CommandError("--dir and --tag are required (or use --write-template)")
        owner = None
        if not o["dry_run"]:
            if not o["owner_email"]:
                raise CommandError("--owner-email is required unless --dry-run")
            U = get_user_model()
            owner = U.objects.filter(email__iexact=o["owner_email"]).first()
            if owner is None:
                raise CommandError(f"no user with e-mail {o['owner_email']}")
        rep = import_folder(Path(o["dir"]), owner, o["tag"], dry_run=o["dry_run"])
        for w in rep.warnings:
            self.stdout.write(self.style.WARNING(f"[warn] {w}"))
        for e in rep.errors:
            self.stdout.write(self.style.ERROR(f"[error] {e}"))
        self.stdout.write(f"rows: {rep.counts}")
        if rep.errors:
            raise CommandError(f"{len(rep.errors)} error(s); nothing was imported.")
        self.stdout.write(self.style.SUCCESS("dry run OK (nothing written)" if o["dry_run"] else "imported"))
