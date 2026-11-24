# Fish Doctor (Gemini) Disease Diagnosis — Accuracy Evaluation

**Run date:** 2026-07-22 20:00

**Test set:** research\disease_diagnosis_eval\test_images

**Models used (fallback order):** models/gemini-2.5-flash-lite, models/gemini-2.5-flash

**Total images evaluated:** 96

**Note:** This run was interrupted before completing all classes/images (e.g. Ctrl+C or daily API quota exhausted). Results below reflect only the images actually evaluated up to that point; resume with `--resume-csv` to complete the rest.

**Overall accuracy:** 59/96 = **61.46%**

**Average response time:** 11.44s per image

## Per-class accuracy

| Class | Correct | Total | Accuracy |
|---|---|---|---|
| Bacterial diseases - Aeromoniasis | 11 | 15 | 73.3% |
| Bacterial gill disease | 8 | 15 | 53.3% |
| Bacterial Red disease | 11 | 15 | 73.3% |
| Fungal diseases Saprolegniasis | 8 | 15 | 53.3% |
| Healthy Fish | 11 | 15 | 73.3% |
| Parasitic diseases | 10 | 15 | 66.7% |
| Viral diseases White tail disease | 0 | 6 | 0.0% |

## Methodology notes

- Ground truth = source dataset folder label (expert/vet-labelled, see dataset source).
- A prediction counts as correct if the AI's full response text contains at least one keyword expected for that class (see `CLASS_KEYWORDS` in `evaluate_disease_diagnosis.py`) — exact string matching isn't meaningful for free-text LLM output.
- This evaluates the exact production code path (same prompt builder, model list, and extraction helpers as the live app) so results reflect real farmer-facing behaviour.
- Response time is wall-clock time for the Gemini API call only (excludes image loading / disk I/O).
