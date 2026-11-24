"""
farm/services/farm_data_import.py
─────────────────────────────────────────────────────────────────────────────
Import REAL farm records (CSV) so the paper can report real-data results
(Major #2 growth model, Major #5 feed model / FCR).

Design rules
  * all-or-nothing: if any row has an error NOTHING is written (one DB
    transaction); warnings do not block the import;
  * idempotent: re-importing the same files updates rows instead of duplicating;
  * every imported batch is tagged `[IMPORT:<tag>]` at the start of
    FishBatch.notes, so real farm data can always be told apart from demo data
    (no schema change / migration needed);
  * nothing is invented: missing optional files simply mean "no data".

Files (all UTF-8 CSV, ISO dates YYYY-MM-DD) — see research/real_data_templates/
  batches.csv    batch_ref,pond,species,stocking_date,initial_count,initial_avg_weight_g,notes
  growth.csv     batch_ref,date,avg_weight_g,surviving_count
  feed.csv       batch_ref,date,feed_kg            (one aggregated row per batch/day)
  mortality.csv  batch_ref,date,count,cause        (optional)
  water.csv      pond,timestamp,water_temp_c,dissolved_oxygen_mg_l,ph   (optional)
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from django.db import transaction
from django.utils import timezone

SPECIES = {"tilapia", "catfish", "carp", "other"}
CAUSES = {"disease", "oxygen", "temperature", "predator", "unknown", "other"}
REQUIRED = {
    "batches.csv": ["batch_ref", "pond", "species", "stocking_date", "initial_count", "initial_avg_weight_g"],
    "growth.csv": ["batch_ref", "date", "avg_weight_g", "surviving_count"],
    "feed.csv": ["batch_ref", "date", "feed_kg"],
    "mortality.csv": ["batch_ref", "date", "count"],
    "water.csv": ["pond", "timestamp", "water_temp_c", "dissolved_oxygen_mg_l", "ph"],
}
OPTIONAL_FILES = {"mortality.csv", "water.csv"}
TAG_RE = re.compile(r"^\[IMPORT:([^\]]+)\]")


def tag_prefix(tag: str) -> str:
    return f"[IMPORT:{tag}]"


@dataclass
class ImportReport:
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)
    written: bool = False

    def err(self, file, row, msg):
        self.errors.append(f"{file} row {row}: {msg}")

    def warn(self, file, row, msg):
        self.warnings.append(f"{file} row {row}: {msg}")

    @property
    def ok(self):
        return not self.errors


# ── parsing helpers ──────────────────────────────────────────────────────────
def _read(path: Path, report: ImportReport):
    if not path.exists():
        if path.name not in OPTIONAL_FILES:
            report.err(path.name, 0, "required file is missing")
        return []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        cols = [c.strip() for c in (reader.fieldnames or [])]
        missing = [c for c in REQUIRED[path.name] if c not in cols]
        if missing:
            report.err(path.name, 1, f"missing columns: {missing}")
            return []
        return [({k.strip(): (v or "").strip() for k, v in r.items() if k}, i)
                for i, r in enumerate(reader, start=2)]


def _date(s):
    return date.fromisoformat(s)


def _num(s, lo, hi, what):
    x = float(s)
    if not (lo <= x <= hi):
        raise ValueError(f"{what} {x} outside plausible range [{lo}, {hi}]")
    return x


def _int(s, lo, hi, what):
    x = float(s)
    if x != int(x) or not (lo <= x <= hi):
        raise ValueError(f"{what} {s!r} must be an integer in [{lo}, {hi}]")
    return int(x)


def parse_and_validate(folder: Path) -> tuple[dict, ImportReport]:
    """Parse every file and validate it. Pure: touches no database."""
    rep = ImportReport()
    data = {"batches": {}, "growth": {}, "feed": {}, "mortality": {}, "water": []}

    for r, i in _read(folder / "batches.csv", rep):
        try:
            ref = r["batch_ref"]
            if not ref:
                raise ValueError("batch_ref is empty")
            if ref in data["batches"]:
                raise ValueError(f"duplicate batch_ref {ref!r}")
            sp = r["species"].lower()
            if sp not in SPECIES:
                raise ValueError(f"species {sp!r} not in {sorted(SPECIES)}")
            if not r["pond"]:
                raise ValueError("pond is empty")
            data["batches"][ref] = {
                "pond": r["pond"], "species": sp, "stocking_date": _date(r["stocking_date"]),
                "initial_count": _int(r["initial_count"], 1, 10_000_000, "initial_count"),
                "initial_avg_weight_g": _num(r["initial_avg_weight_g"], 0.01, 5000, "initial_avg_weight_g"),
                "notes": r.get("notes", ""), "_row": i}
        except (ValueError, KeyError) as e:
            rep.err("batches.csv", i, str(e))

    def known(file, ref, i):
        if ref not in data["batches"]:
            rep.err(file, i, f"unknown batch_ref {ref!r} (not in batches.csv)")
            return False
        return True

    for r, i in _read(folder / "growth.csv", rep):
        try:
            if not known("growth.csv", r["batch_ref"], i):
                continue
            b = data["batches"][r["batch_ref"]]
            d = _date(r["date"])
            if d < b["stocking_date"]:
                raise ValueError("date is before stocking_date")
            if d > timezone.now().date():
                raise ValueError("date is in the future")
            key = (r["batch_ref"], d)
            if key in data["growth"]:
                raise ValueError("duplicate (batch_ref, date)")
            w = _num(r["avg_weight_g"], 0.01, 5000, "avg_weight_g")
            n = _int(r["surviving_count"], 0, b["initial_count"], "surviving_count")
            data["growth"][key] = {"avg_weight_g": w, "surviving_count": n, "_row": i}
        except (ValueError, KeyError) as e:
            rep.err("growth.csv", i, str(e))

    for r, i in _read(folder / "feed.csv", rep):
        try:
            if not known("feed.csv", r["batch_ref"], i):
                continue
            d = _date(r["date"])
            key = (r["batch_ref"], d)
            if key in data["feed"]:
                raise ValueError("duplicate (batch_ref, date): aggregate feed per day into one row")
            if d < data["batches"][r["batch_ref"]]["stocking_date"]:
                raise ValueError("date is before stocking_date")
            data["feed"][key] = {"feed_kg": _num(r["feed_kg"], 0, 100_000, "feed_kg"), "_row": i}
        except (ValueError, KeyError) as e:
            rep.err("feed.csv", i, str(e))

    for r, i in _read(folder / "mortality.csv", rep):
        try:
            if not known("mortality.csv", r["batch_ref"], i):
                continue
            cause = (r.get("cause") or "unknown").lower()
            if cause not in CAUSES:
                raise ValueError(f"cause {cause!r} not in {sorted(CAUSES)}")
            d = _date(r["date"])
            key = (r["batch_ref"], d, cause)
            if key in data["mortality"]:
                raise ValueError("duplicate (batch_ref, date, cause)")
            data["mortality"][key] = {"count": _int(r["count"], 0, 10_000_000, "count"), "_row": i}
        except (ValueError, KeyError) as e:
            rep.err("mortality.csv", i, str(e))

    ponds = {b["pond"] for b in data["batches"].values()}
    for r, i in _read(folder / "water.csv", rep):
        try:
            if r["pond"] not in ponds:
                raise ValueError(f"pond {r['pond']!r} has no batch in batches.csv")
            ts = datetime.fromisoformat(r["timestamp"])
            data["water"].append({
                "pond": r["pond"], "timestamp": ts,
                "water_temp_c": _num(r["water_temp_c"], 0, 45, "water_temp_c"),
                "dissolved_oxygen_mg_l": _num(r["dissolved_oxygen_mg_l"], 0, 20, "dissolved_oxygen_mg_l"),
                "ph": _num(r["ph"], 3, 11, "ph"), "_row": i})
        except (ValueError, KeyError) as e:
            rep.err("water.csv", i, str(e))

    _consistency_warnings(data, rep)
    rep.counts = {"batches": len(data["batches"]), "growth": len(data["growth"]),
                  "feed": len(data["feed"]), "mortality": len(data["mortality"]),
                  "water": len(data["water"])}
    return data, rep


def _consistency_warnings(data, rep):
    """Non-blocking plausibility checks (a farmer's notebook is rarely perfect)."""
    by_batch = {}
    for (ref, d), g in data["growth"].items():
        by_batch.setdefault(ref, []).append((d, g))
    for ref, rows in by_batch.items():
        rows.sort(key=lambda x: x[0])
        for (d0, g0), (d1, g1) in zip(rows, rows[1:]):
            if g1["surviving_count"] > g0["surviving_count"]:
                rep.warn("growth.csv", g1["_row"], f"{ref}: surviving_count increased since {d0}")
            if g1["avg_weight_g"] < g0["avg_weight_g"] * 0.8:
                rep.warn("growth.csv", g1["_row"], f"{ref}: avg weight dropped >20 % since {d0}")
            if (d1 - d0).days > 30:
                rep.warn("growth.csv", g1["_row"], f"{ref}: {(d1 - d0).days}-day gap (>30 d is skipped by the ML evaluation)")
        if len(rows) < 2:
            rep.warn("growth.csv", rows[0][1]["_row"], f"{ref}: only one growth record; no gain can be computed")
    for (ref, d), f in data["feed"].items():
        b = data["batches"][ref]
        biomass = b["initial_count"] * b["initial_avg_weight_g"] / 1000
        if f["feed_kg"] > 0.2 * max(biomass, 1.0) * 5:
            rep.warn("feed.csv", f["_row"], f"{ref} {d}: feed {f['feed_kg']} kg is very high vs stocking biomass {biomass:.1f} kg")
    for ref in data["batches"]:
        if not any(k[0] == ref for k in data["feed"]):
            rep.warn("feed.csv", 0, f"{ref}: no feed rows, FCR cannot be computed")


# ── database write ───────────────────────────────────────────────────────────
def import_folder(folder: Path, owner, tag: str, dry_run: bool = False) -> ImportReport:
    from farm.models import FeedLog, FishBatch, GrowthRecord, MortalityLog, Pond, WeatherRecord

    data, rep = parse_and_validate(Path(folder))
    if not rep.ok or dry_run:
        return rep
    prefix = tag_prefix(tag)
    with transaction.atomic():
        ponds = {}
        for name in {b["pond"] for b in data["batches"].values()}:
            ponds[name], _ = Pond.objects.get_or_create(
                owner=owner, name=name, defaults={"area_m2": 1, "max_depth_m": 1})
        batches = {}
        for ref, b in data["batches"].items():
            notes = f"{prefix}[{ref}] {b['notes']}".strip()
            existing = FishBatch.objects.filter(pond=ponds[b["pond"]], notes__startswith=f"{prefix}[{ref}]").first()
            fields = dict(species=b["species"], stocking_date=b["stocking_date"],
                          initial_count=b["initial_count"], initial_avg_weight_g=b["initial_avg_weight_g"],
                          notes=notes)
            if existing:
                for k, v in fields.items():
                    setattr(existing, k, v)
                existing.save()
                batches[ref] = existing
            else:
                batches[ref] = FishBatch.objects.create(pond=ponds[b["pond"]], **fields)
        for (ref, d), g in data["growth"].items():
            GrowthRecord.objects.update_or_create(
                batch=batches[ref], date=d,
                defaults={"avg_weight_g": g["avg_weight_g"], "surviving_count": g["surviving_count"]})
        for (ref, d), f in data["feed"].items():
            FeedLog.objects.update_or_create(
                batch=batches[ref], date=d,
                defaults={"feed_amount_kg": f["feed_kg"], "auto_calculated": False})
        for (ref, d, cause), m in data["mortality"].items():
            MortalityLog.objects.update_or_create(
                batch=batches[ref], date=d, cause=cause, defaults={"count": m["count"]})
        for w in data["water"]:
            ts = w["timestamp"] if timezone.is_aware(w["timestamp"]) else timezone.make_aware(w["timestamp"])
            WeatherRecord.objects.update_or_create(
                pond=ponds[w["pond"]], timestamp=ts, source="manual",
                defaults={"water_temp_c": w["water_temp_c"],
                          "dissolved_oxygen_mg_l": w["dissolved_oxygen_mg_l"], "ph": w["ph"]})
    rep.written = True
    return rep
