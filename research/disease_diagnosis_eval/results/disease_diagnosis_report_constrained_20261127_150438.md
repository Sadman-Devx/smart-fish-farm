# Fish Doctor disease diagnosis — evaluation (constrained)

## 1. Setup

| Item | Value |
|---|---|
| Mode | constrained |
| Models | models/gemini-3.5-flash |
| Seed | 42 |
| Images/class requested | 50 |
| Language | English |
| Dataset | D:\datasets\Train |
| CSV | D:\smart-fish-farm\research\disease_diagnosis_eval\results\disease_diagnosis_eval_20261125_224009.csv |
| Resume | True |
| Images evaluated / API errors | 350 / 127 |

## 2. Overall

- Accuracy: **178/350 = 50.9%** (95% Wilson CI 45.6%–56.1%)
- Macro-F1: 0.520; macro-recall: 0.509; Cohen's κ: 0.436
- Predicted 'Other / cannot determine' or ambiguous: 10.3%
- Mean response time: 31.75 s per image
- Distinct raw name strings: 8 over 350 images -> collapse to 8 labels

## 3. Per-class (recall with 95% Wilson CI)

| Class | n | Precision | Recall [95% CI] | F1 |
|---|---|---|---|---|
| Healthy | 50 | 0.772 | 0.880 [0.76, 0.94] | 0.822 |
| Bacterial - Aeromoniasis | 50 | 0.426 | 0.460 [0.33, 0.60] | 0.442 |
| Bacterial gill disease | 50 | 0.775 | 0.620 [0.48, 0.74] | 0.689 |
| Bacterial red disease | 50 | 0.417 | 0.400 [0.28, 0.54] | 0.408 |
| Fungal - Saprolegniasis | 50 | 0.508 | 0.600 [0.46, 0.72] | 0.550 |
| Parasitic disease | 50 | 0.605 | 0.460 [0.33, 0.60] | 0.523 |
| Viral - White tail disease | 50 | 0.389 | 0.140 [0.07, 0.26] | 0.206 |

## 4. Confusion matrix (rows = true, columns = predicted)

| true \ pred | Healthy | Bacterial - Aeromoniasis | Bacterial gill disease | Bacterial red disease | Fungal - Saprolegniasis | Parasitic disease | Viral - White tail disease | Other / cannot determine |
|---|---|---|---|---|---|---|---|---|
| Healthy | 44 | 0 | 0 | 2 | 1 | 0 | 1 | 2 |
| Bacterial - Aeromoniasis | 0 | 23 | 6 | 9 | 5 | 2 | 0 | 5 |
| Bacterial gill disease | 7 | 0 | 31 | 2 | 2 | 7 | 0 | 1 |
| Bacterial red disease | 1 | 17 | 2 | 20 | 2 | 1 | 1 | 6 |
| Fungal - Saprolegniasis | 2 | 2 | 0 | 5 | 30 | 0 | 4 | 7 |
| Parasitic disease | 1 | 9 | 0 | 2 | 3 | 23 | 5 | 7 |
| Viral - White tail disease | 2 | 3 | 1 | 8 | 16 | 5 | 7 | 8 |

## 5. Failure analysis (weakest class first)

- **Viral - White tail disease**: recall 14.0% (7/50); mostly confused with: Fungal - Saprolegniasis ×16, Bacterial red disease ×8, Other / cannot determine ×8
- **Bacterial red disease**: recall 40.0% (20/50); mostly confused with: Bacterial - Aeromoniasis ×17, Other / cannot determine ×6, Bacterial gill disease ×2
- **Bacterial - Aeromoniasis**: recall 46.0% (23/50); mostly confused with: Bacterial red disease ×9, Bacterial gill disease ×6, Fungal - Saprolegniasis ×5
- **Parasitic disease**: recall 46.0% (23/50); mostly confused with: Bacterial - Aeromoniasis ×9, Other / cannot determine ×7, Viral - White tail disease ×5
- **Fungal - Saprolegniasis**: recall 60.0% (30/50); mostly confused with: Other / cannot determine ×7, Bacterial red disease ×5, Viral - White tail disease ×4
- **Bacterial gill disease**: recall 62.0% (31/50); mostly confused with: Healthy ×7, Parasitic disease ×7, Bacterial red disease ×2
- **Healthy**: recall 88.0% (44/50); mostly confused with: Bacterial red disease ×2, Other / cannot determine ×2, Fungal - Saprolegniasis ×1

Look at the actual images of the weakest class before writing the explanation: the table shows *what* it was mistaken for, not *why*.

## 6. Abstract sentence (generated from this CSV)

> On 350 labelled images (7 classes, constrained output), the Fish Doctor agent reached an accuracy of 50.9% (95% Wilson CI 45.6%-56.1%) and a macro-F1 of 0.52; the weakest class was Viral - White tail disease (recall 14.0%, n = 50).

## 7. API errors (127)

- Bacterial diseases - Aeromoniasis (216).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (6).jpeg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (112).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (95).jpg: models/gemini-3.5-flash: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan
- Bacterial diseases - Aeromoniasis (216).jpg: models/gemini-3.5-flash: 403 PERMISSION_DENIED. {'error': {'code': 403, 'message': 'The Gemini API free tier is not available for this proje
- Bacterial diseases - Aeromoniasis (216).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (31).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (57).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (230).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (204).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (222).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (46).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (212).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (225).jpg: models/gemini-3.5-flash: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan
- Bacterial diseases - Aeromoniasis (212).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (225).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (63).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (217).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (149).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (178).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial diseases - Aeromoniasis (29).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (159).jpg: models/gemini-3.5-flash: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan
- Bacterial diseases - Aeromoniasis (217).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (159).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (202).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (128).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (206).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (62).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (108).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (71).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (182).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (83).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (8).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (219).jpg: models/gemini-3.5-flash: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan
- Bacterial gill disease (128).jpg: models/gemini-3.5-flash: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan
- Bacterial gill disease (128).jpg: models/gemini-3.5-flash: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan
- Bacterial gill disease (128).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (206).jpg: models/gemini-3.5-flash: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan
- Bacterial gill disease (128).jpg: models/gemini-3.5-flash: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan
- Bacterial gill disease (71).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (182).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (83).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (8).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (52).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (36).jpg: models/gemini-3.5-flash: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan
- Bacterial gill disease (33).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (4).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (12).jpeg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (160).jpg: models/gemini-3.5-flash: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in de
- Bacterial gill disease (181).jpg: models/gemini-3.5-flash: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan
