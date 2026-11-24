"""
farm/services/disease_labels.py
─────────────────────────────────────────────────────────────────────────────
Single source of truth for the 7 disease classes used by the Fish Doctor
evaluation (Kaggle "Freshwater Fish Disease Aquaculture in South Asia").

Reviewer point (Major #4): the model's free-text disease name was matched to
the ground truth by searching the whole reply for keywords, which is lenient
(a reply that merely *mentions* "fungal" counts) and made the number of
"distinct disease names" meaningless. This module defines

  * LABELS            - the closed label set (also the JSON-schema enum that is
                        sent to Gemini in the constrained evaluation mode)
  * FOLDER_TO_LABEL   - dataset folder name -> canonical label
  * strict_label()    - maps a *diagnosis name* (not the whole reply) to exactly
                        one label, or OTHER when zero or several labels match
  * lenient_label_in_text() - the legacy whole-text matcher, kept only so the
                        old and new protocols can be compared in the report
"""
from __future__ import annotations

import re

HEALTHY = "Healthy"
AEROMONIASIS = "Bacterial - Aeromoniasis"
GILL = "Bacterial gill disease"
RED = "Bacterial red disease"
FUNGAL = "Fungal - Saprolegniasis"
PARASITIC = "Parasitic disease"
WHITE_TAIL = "Viral - White tail disease"
OTHER = "Other / cannot determine"

CLASS_LABELS = [HEALTHY, AEROMONIASIS, GILL, RED, FUNGAL, PARASITIC, WHITE_TAIL]
LABELS = CLASS_LABELS + [OTHER]          # closed set offered to the model

# Dataset folder names (normalised) -> label
_FOLDER_TO_LABEL_RAW = {
    "Healthy Fish": HEALTHY,
    "Bacterial diseases - Aeromoniasis": AEROMONIASIS,
    "Bacterial gill disease": GILL,
    "Bacterial Red disease": RED,
    "Fungal diseases - Saprolegniasis": FUNGAL,
    "Parasitic diseases": PARASITIC,
    "Viral diseases - White tail disease": WHITE_TAIL,
}


def normalize(name: str) -> str:
    """Ignore case, dashes and repeated whitespace."""
    return re.sub(r"[\s\-_]+", " ", name).strip().lower()


FOLDER_TO_LABEL = {normalize(k): v for k, v in _FOLDER_TO_LABEL_RAW.items()}


def folder_to_label(folder_name: str) -> str | None:
    """Ground-truth label for a dataset folder, or None if unknown."""
    return FOLDER_TO_LABEL.get(normalize(folder_name))


# Keywords that identify a label inside a short *diagnosis name*.
# (English and Bangla; matched on lower-cased text.)
LABEL_KEYWORDS = {
    HEALTHY: ["healthy", "no disease", "no infection", "normal", "সুস্থ",
              "কোনো রোগ নেই", "রোগমুক্ত"],
    AEROMONIASIS: ["aeromoniasis", "aeromonas", "motile aeromonad", "এরোমোনিয়াসিস"],
    GILL: ["gill disease", "bacterial gill", "branchiomycosis", "গিল রোগ", "ফুলকা রোগ"],
    RED: ["red disease", "red spot", "hemorrhagic septicemia", "haemorrhagic septicaemia",
          "লাল রোগ"],
    FUNGAL: ["saprolegnia", "fungal", "fungus", "ছত্রাক"],
    PARASITIC: ["parasit", "ich ", "white spot", "argulus", "lernaea", "প্যারাসাইট", "পরজীবী"],
    WHITE_TAIL: ["white tail", "macrobrachium", "nodavirus", "viral", "virus",
                 "সাদা লেজ", "ভাইরাস"],
}

# Legacy keywords (identical to the old CLASS_KEYWORDS) for the lenient protocol.
LEGACY_KEYWORDS = {
    HEALTHY: ["healthy", "no disease", "no infection", "সুস্থ", "কোনো রোগ নেই", "রোগমুক্ত"],
    AEROMONIASIS: ["aeromoniasis", "aeromonas", "এরোমোনিয়াসিস"],
    GILL: ["gill disease", "bacterial gill", "গিল রোগ", "ফুলকা রোগ"],
    RED: ["red disease", "hemorrhagic septicemia", "লাল রোগ"],
    FUNGAL: ["saprolegnia", "fungal", "ছত্রাক"],
    PARASITIC: ["parasit", "প্যারাসাইট", "পরজীবী"],
    WHITE_TAIL: ["white tail", "viral", "সাদা লেজ", "ভাইরাস"],
}


def labels_in_text(text: str, keywords: dict[str, list[str]] = LABEL_KEYWORDS) -> list[str]:
    """All labels having at least one keyword in `text` (padded so 'ich ' works)."""
    t = f" {text.lower()} "
    return [lab for lab in CLASS_LABELS if any(kw in t for kw in keywords[lab])]


# Disease families: a name that names two different families ("bacterial or
# fungal infection") is a hedge, not a diagnosis.
_FAMILY_WORDS = {
    "bacterial": ["bacteri", "aeromon", "red disease", "gill disease", "ব্যাকটেরিয়া"],
    "fungal": ["fung", "saprolegnia", "ছত্রাক"],
    "parasitic": ["parasit", "white spot", "প্যারাসাইট", "পরজীবী"],
    "viral": ["viral", "virus", "white tail", "ভাইরাস", "সাদা লেজ"],
}


def _families(text: str) -> set[str]:
    t = text.lower()
    return {fam for fam, ws in _FAMILY_WORDS.items() if any(w in t for w in ws)}


def strict_label(diagnosis_name: str) -> str:
    """
    Map a diagnosis *name* to exactly one label.
    Zero matches or more than one match (e.g. "bacterial or fungal infection")
    -> OTHER, which is always counted as a wrong prediction for a real class.
    An exact label string (constrained JSON mode) is returned unchanged.
    """
    if not diagnosis_name:
        return OTHER
    if diagnosis_name in LABELS:
        return diagnosis_name
    if len(_families(diagnosis_name)) > 1:
        return OTHER
    found = labels_in_text(diagnosis_name)
    return found[0] if len(found) == 1 else OTHER


def lenient_label_in_text(ground_truth_label: str, full_reply: str) -> bool:
    """Legacy protocol: correct if ANY expected keyword occurs anywhere in the reply."""
    kws = LEGACY_KEYWORDS.get(ground_truth_label, [])
    t = full_reply.lower()
    return any(kw in t for kw in kws)
