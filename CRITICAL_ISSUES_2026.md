# Critical Issues Analysis - Stage 2 Delay & Thermal Model
**Date**: February 16, 2026
**House**: 850 sqft, built 1920s

> **Review notes (LAB-531, 2026-12-29):**
> - None of `packages/climate-*` is loaded in production Home Assistant. Live HA runs its own
>   `thermostat_*` packages and the Thermostat hub automations; this thermal model is legacy.
> - Issue 1: the "simpler approach" below (`optimal_delay = t1_only - target_cycle`) is wrong.
>   The correct delay is `P1 * (T - P12) / (P1 - P12)`; see the Optimal Stage 2 Delay sensor.
> - Issue 5 / Fix 3 (make the firmware wait for HA's `stage2_should_engage`): not adopted. Stage 2
>   would then depend on HA being up, and the firmware must heat on its own when HA is offline.

## Executive Summary

Multiple critical issues identified in the thermal model and stage 2 delay system:

1. **Stage 2 Delay Calculation Logic is Fundamentally Flawed**
2. **Optimal Delay Not Being Applied to ESPHome**
3. **Thermal Model Parameters Inappropriate for Small/Old House**
4. **Missing Sensor Used in Predictions**
5. **Cycle Time Recommendations Incorrect**

---

## Issue 1: Stage 2 Delay Calculation Logic Error (CRITICAL)

### Location
`packages/climate-supporting-entities/thermal-model.yaml`, lines 449-498

### Problem
The calculation of optimal stage 2 delay is mathematically incorrect. Current logic:

```yaml
{% set optimal = target_cycle - predicted_both_stages %}
```

**Example scenario:**
- Target cycle time: 25 minutes
- Predicted time with both stages: 15 minutes
- Calculated optimal delay: 25 - 15 = **10 minutes**

**What this means:** Run stage 1 for 10 min, then engage stage 2, total cycle ~15 min (not 25!)

### Root Cause
The formula calculates "how long to run stage 1 before stage 2" but doesn't account for the fact that stage 2 acceleration changes the total cycle time calculation.

### Correct Logic
The optimal delay should be calculated by solving:
```
(delay × stage1_net_rate) + ((total_time - delay) × both_stages_net_rate) = temp_needed
```

Solving for delay given `total_time = target_cycle`:
```
delay = (target_cycle × both_stages_rate - temp_needed) / (both_stages_rate - stage1_rate)
```

Or simpler approach:
```
# Time to cover temp_needed with stage 1 only
t1_only = temp_needed / stage1_net_rate

# Time saved by stage 2
time_saved_per_min = (both_stages_rate - stage1_rate) / 60

# Delay needed to hit target
optimal_delay = t1_only - target_cycle
```

### Impact
- Stage 2 engages too early or too late
- Thermal model cannot optimize properly
- Excessive cycling or overshooting setpoint

---

## Issue 2: Optimal Delay Automation Conditions Too Restrictive

### Location
`packages/climate-automations/thermal-model-learning.yaml`, lines 499-589

### Problem
The `thermal_model_apply_optimal_delay` automation has conditions that prevent it from running:

1. **Only runs when heating/cooling is OFF** (lines 551-556)
2. **Only runs during heating season** (outdoor < 15°C / 59°F) (lines 559-565)
3. **Only updates if value different** (line 570)

### Root Cause
Conservative design to avoid changing delay mid-cycle, but triggers are insufficient:
- Heating stopped trigger: ✓ Good
- Preset changed trigger: ✗ Only works if not heating
- Periodic trigger (hourly): ✗ Only if not heating
- Optimal delay changed: ✗ Only if not heating

**Real scenario:** User changes preset during heating → delay doesn't update until cycle ends

### Impact
- Delay changes are delayed (ironic!)
- Preset switches don't immediately apply new optimal delays
- System stuck with old delay for entire heating cycle

---

## Issue 3: House Configuration Not Set for 850sqft 1920s House

### Location
`packages/climate-supporting-entities/thermal-model.yaml`, lines 227-245

### Current Defaults
- `thermostat_house_square_feet`: **2000 sqft** (should be 850)
- `thermostat_house_year_built`: **1980** (should be 1920)

### Calculated Impact
**Recommended cycle time calculation** (lines 260-291):
- Current (2000 sqft, 1980): 25 minutes
- Correct (850 sqft, 1920): 18 - 2 = **16 minutes**

**Mismatch:** System targets 25-minute cycles for a house that should complete in 16 minutes!

### Secondary Effects
Small, old houses have:
- **Lower thermal mass** → faster temperature changes → need shorter cycles
- **Higher heat loss** → more heat escapes → higher heat loss coefficient
- **Faster heating** → small volume heats quickly → higher °C/hr rates

Current defaults appropriate for well-insulated 2000 sqft home will cause:
- Overshooting setpoint
- Excessive stage 2 usage (or none at all)
- Incorrect learning convergence

---

## Issue 4: Missing Sensor Configuration

### Location
`packages/climate-supporting-entities/thermal-model.yaml`, lines 373-381

### Problem
The `sensor.current_heat_loss_rate` calculation references:
```yaml
{% set outdoor = states('sensor.outdoor_temperature_celsius_model') | float(0) %}
```

But previously, the code used `sensor.outdoor_temperature_celsius` (created in THERMAL_MODEL_FIXES.md).

### Root Cause
Inconsistent sensor naming between files. The sensor exists as `sensor.outdoor_temperature_celsius_model` in `climate-sensors.yaml` line 99-112.

### Status
**Actually NOT an issue** - verified sensor exists. But naming inconsistency is confusing.

---

## Issue 5: Stage 2 Engagement Logic Bypasses Delay

### Location
`thermostat-config/packages/climate.yaml`, lines 104-127

### Current Flow
```cpp
// Line 104-107: Wait for delay OR heating stops OR force requested
- wait_until:
    timeout: !lambda "return id(stage2_delay_minutes).state * 60 * 1000;"
    condition:
      lambda: 'return !id(heat_stage1_relay).state || id(force_stage_2_requested);'

// Line 109-119: If still heating and stage 2 not on, engage stage 2
- if:
    condition:
      lambda: 'return id(heat_stage1_relay).state && !id(heat_stage2_relay).state;'
    then:
      - switch.turn_on: heat_stage2_relay
```

### Problem
**No check for `binary_sensor.stage2_should_engage`** from Home Assistant!

The documentation (STAGE2_IMPROVEMENTS.md, AGENTS.md) says stage 2 logic uses `binary_sensor.stage2_should_engage`, but the ESPHome code doesn't check it.

### Root Cause
Incomplete implementation of smart stage 2 control. The sensor exists in HA but isn't imported or used in ESPHome climate action.

### Impact
- Near-setpoint inhibit doesn't work during delay timeout
- Large delta trigger doesn't force early engagement
- Stage 2 "should engage" logic is calculated but ignored

---

## Issue 6: Prediction Sensors May Return 999 on Low Confidence

### Location
`packages/climate-supporting-entities/thermal-model.yaml`, lines 387-443

### Problem
Both prediction sensors return `999` when `net_heating_rate <= 0`:

```yaml
{% if net_heating_rate <= 0 %}
  999
{% else %}
  {{ ((temp_needed / net_heating_rate) * 60) | round(0) }}
{% endif %}
```

This happens when:
- Heat loss > heating rate (house losing heat faster than furnace adds it)
- Confidence ≤ 35% (heat loss set to 0, but stage1_rate might be very low)

### Impact
When confidence is low or conditions extreme:
- Predictions show 999 minutes
- Optimal delay calculation uses these 999 values
- Results in nonsensical delay values (clamped to 1-30 range, but still wrong)

---

## Issue 7: Thermal Model Unit Consistency (PARTIALLY FIXED)

### Status
**Mostly resolved** by THERMAL_MODEL_FIXES.md, but some edge cases remain:

### Remaining Issues
1. `thermal_model_track_cycle_start` has backwards compatibility for Fahrenheit start_temp (lines 451-454):
```yaml
{% if avg_raw > 45 %}
  {% set avg_c = (avg_raw - 32) * 5 / 9 %}
{% endif %}
```
This suggests old data might be in Fahrenheit, creating confusion.

2. Learning automation condition (line 74) uses hard-coded Fahrenheit tolerance:
```yaml
{{ current_c >= (setpoint_c - (0.5 * 5 / 9)) }}
```
Should use Celsius tolerance directly: `0.28` instead of converting `0.5°F`.

---

## Issue 8: Small House Heating Rate Bounds Too Restrictive

### Location
`packages/climate-automations/thermal-model-learning.yaml`, lines 605-609

### Current Safety Bounds
```yaml
# Stage 1: 0.4-8.0 °C/hr
# Stage 2 add: 0.2-6.0 °C/hr
# Loss coeff: 0.1-2.5
{{ stage1_rate > 8.0 or stage1_rate < 0.4 or
   stage2_add > 6.0 or stage2_add < 0.2 or
   heat_loss_coeff > 2.5 or heat_loss_coeff < 0.1 }}
```

### Problem for 850sqft House
Small houses can legitimately heat much faster:
- 850 sqft with typical 60,000 BTU furnace
- Volume: ~850 × 8ft ceiling = 6,800 cubic feet
- Heat capacity of air: ~0.018 BTU/ft³/°F
- Theoretical max: 60,000 / (6,800 × 0.018) ≈ **490°F/hr** ≈ **272°C/hr**

Even accounting for losses, duct inefficiency, etc., a small house could realistically see:
- **Stage 1: 3-6 °C/hr** (typical furnace stage 1)
- **Stage 2: 4-8 °C/hr additional** (stage 2 adds significant heat)

**Current 8.0 °C/hr limit for stage 1 is reasonable**, but stage 2 additional might be too low.

### Impact
If house heats faster than expected (small volume), safety reset triggers incorrectly.

---

## Priority Ranking

1. **CRITICAL - Fix stage 2 delay calculation logic** (Issue 1)
2. **CRITICAL - Set house size/year correctly** (Issue 3)
3. **HIGH - Import and use stage2_should_engage in ESPHome** (Issue 5)
4. **MEDIUM - Relax automation conditions** (Issue 2)
5. **MEDIUM - Handle 999 prediction values** (Issue 6)
6. **LOW - Adjust safety bounds for small houses** (Issue 8)
7. **LOW - Clean up unit consistency** (Issue 7)

---

## Recommended House-Specific Settings

For **850 sqft, 1920s construction**:

### Initial Values
```yaml
thermostat_house_square_feet: 850
thermostat_house_year_built: 1920
thermostat_target_cycle_time: 16  # Auto-calculated from house params
```

### Expected Learned Values
```yaml
# Stage 1 heating rates (per preset)
thermostat_stage1_heating_rate_*: 2.5-4.0 °C/hr  # Faster than default 1.5

# Stage 2 additional rates
thermostat_stage2_additional_rate_*: 2.0-3.5 °C/hr  # More impact in small space

# Heat loss coefficients
thermostat_heat_loss_coefficient_*: 0.8-1.5  # Higher than default 0.5 (leaky old house)

# Optimal delays (derived)
sensor.optimal_stage_2_delay: 2-8 minutes  # Shorter than default 5
```

### Urgency Factors (may need tuning)
Small houses respond quickly, so urgency multipliers matter less:
```yaml
Home: 1.0x (standard)
Away: 1.2x (less aggressive than 1.5x - house cools fast anyway)
Sleep: 1.1x (minimal change)
Boost: 0.7x (less aggressive than 0.5x - already heats fast)
```
