# Methods export

Source of profiles: shipped defaults (DEFAULT_FEEDING_PROFILES).

Fallbacks: default rate 3.0 %, default temperature 26.0 °C.

## Terminology

- **TemperatureEfficiency / TF** = `temperature_factor()` — multiplier on the *ambient* temperature.
- **Profile rate** = `r(T_water)` — baseline % of biomass chosen by the *water* temperature.
- The two are different quantities; do not use one name for both.

## Parameter provenance (state this in the paper)

- **profile_rates**: Default FeedingProfile rates (1.5-4.0 % BW/day): engineering approximation, not calibrated; editable per farm in the database.
- **TEMP_FACTORS**: Appetite multiplier by temperature band: engineering approximation, not calibrated.
- **SIZE_FACTORS**: Size multiplier: engineering approximation consistent with the qualitative guidance that feeding rate (% BW) falls as fish grow; not a peer-reviewed table.

## Files

- `feeding_profiles.tex`
- `feed_factors.tex`
- `feed_formula.tex`
- `feeding_profiles.md`
- `gemini_prompt_bn.txt`
- `gemini_prompt_en.txt`
- `METHODS_EXPORT.md`
