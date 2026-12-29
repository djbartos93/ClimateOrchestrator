# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

ClimateOrchestrator has two parts:

1. **ESPHome thermostat** (`thermostat-config/`): ESP32-S3 firmware for the house's only heat source. Dual-stage heating, cooling, humidifier, Ecobee passthrough, safety interlocks.
2. **Home Assistant packages** (`packages/`): the three YAML packages production HA loads for the thermostat (room averages, humidifier setpoint, helpers, status sensors).

The scheduling and control logic around the firmware (mode control, wake preheat, stage 2 assist/backstop, relay self-heal) is swarm-managed in `bmobytes/homelab-infra` `homeassistant/`, not here. README.md lists everything HA needs; Linear LAB-608 has the reasoning.

The YAML "thermal model" (per-preset learning, urgency factors, `stage2_should_engage`) was retired (LAB-179/LAB-193) and removed from this repo. Do not reintroduce it.

## Architecture

### ESPHome Thermostat (`thermostat-config/`)

**Entry point**: `thermostat-config/main.yaml`

The thermostat uses a modular package structure loaded from GitHub:

| Package | Purpose |
|---------|---------|
| `packages/network/wifi.yaml` | WiFi with fallback AP mode |
| `packages/network/ethernet.yaml` | Ethernet (alternative) |
| `packages/hardware.yaml` | I2C bus, PCA9554 I/O expander, RTC, buzzer |
| `packages/globals.yaml` | Global state variables, boot tracking |
| `packages/sensors.yaml` | Temperature/humidity, runtime tracking, binary sensors |
| `packages/switches.yaml` | HVAC relays, humidifier, maintenance modes |
| `packages/numbers.yaml` | Tuning parameters (delays, deadbands, timeouts) |
| `packages/buttons.yaml` | Action buttons (reboot, emergency stop) |
| `packages/climate.yaml` | Main thermostat with dual-stage heating logic |
| `packages/scripts.yaml` | Automation scripts (humidifier, LED, passthrough) |
| `packages/intervals.yaml` | Safety checks and periodic monitoring |
| `packages/esphome-core.yaml` | API, OTA, logging configuration |

**Key Design Patterns**:
- Substitutions in `main.yaml` allow customization without editing packages
- Packages loaded from GitHub branch specified by `github_ref` substitution
- Safety interlocks prevent simultaneous heating/cooling
- Boot lockout prevents HVAC activation during startup
- Interrupted cycle detection extends lockout after unexpected reboot
- Remote sensor failover to local DHT22 if Home Assistant connection lost

### Home Assistant Packages (`packages/`)

| File | Contents |
|------|----------|
| `thermostat_room_sets.yaml` | `sensor.thermostat_average_temperature` (°C, rooms per mode, stale rooms drop out), `sensor.thermostat_target_set_temperature` (°F) |
| `thermostat_sensors.yaml` | Average humidity, humidifier auto/effective setpoint, system mismatch status, heating cycles |
| `thermostat_helpers.yaml` | Room toggles, humidifier manual setpoint, `input_select.house_mode`, passthrough-on-vacation, counters |

Deployed by copying to `/config/packages/` on the production Home Assistant (see README). Keep `unique_id`s stable: entity ids and history hang off them.

## Common Commands

### ESPHome Development

```bash
# Validate thermostat configuration
esphome config thermostat-config/main.yaml

# Compile firmware
esphome compile thermostat-config/main.yaml

# Flash: never without the owner on site and their explicit OK
# esphome run thermostat-config/main.yaml

# View logs only
esphome logs thermostat-config/main.yaml

# Clean build files
esphome clean thermostat-config/main.yaml
```

### Home Assistant Packages

```bash
# Schema check of the packages (local, with a Home Assistant venv)
hass --script check_config -c <dir with configuration.yaml loading packages/>
# On the HA host before any reload
ha core check
```

Reload only the changed domain (`template.reload`, `input_boolean.reload`, ...). No HA restart without the owner's OK.

## File Modification Guidelines

### ESPHome Configuration

| Change Type | File to Edit |
|-------------|--------------|
| User-customizable settings | `main.yaml` substitutions block |
| GPIO pins, I2C devices | `packages/hardware.yaml` |
| HVAC control logic | `packages/climate.yaml` |
| Safety behavior | `packages/intervals.yaml` |
| Sensor definitions | `packages/sensors.yaml` |
| Relay controls | `packages/switches.yaml` |
| Tuning parameters | `packages/numbers.yaml` |
| Scripts | `packages/scripts.yaml` |

**Always validate**: `esphome config thermostat-config/main.yaml`

### Home Assistant Packages

| Change Type | File to Edit |
|-------------|--------------|
| Helpers (input_boolean, input_number, counters) | `thermostat_helpers.yaml` |
| Room averages, target temperature | `thermostat_room_sets.yaml` |
| Humidity, humidifier, status sensors | `thermostat_sensors.yaml` |

Before removing or renaming an entity, check the swarm automations in homelab-infra, HA dashboards and the firmware for references.

## Key Entity Reference

### ESPHome Entities (prefix: `smart_thermostat.`)

| Entity | Purpose |
|--------|---------|
| `climate.smart_thermostat` | Main climate control |
| `sensor.smart_thermostat_effective_temperature` | Current temperature (°C) |
| `sensor.smart_thermostat_local_temperature` | DHT22 sensor |
| `sensor.smart_thermostat_outdoor_humidity` | From Home Assistant (weather station) |
| `binary_sensor.smart_thermostat_heating_active` | Heating on/off |
| `binary_sensor.smart_thermostat_stage_2_active` | Stage 2 on/off |
| `switch.smart_thermostat_heat_stage1_relay` | Stage 1 relay |
| `switch.smart_thermostat_heat_stage2_relay` | Stage 2 relay |
| `switch.smart_thermostat_humidifier_relay` | Humidifier relay |
| `number.smart_thermostat_stage_2_delay` | Stage 2 delay (minutes) |

### Home Assistant Entities (from `packages/`)

| Entity | Purpose |
|--------|---------|
| `sensor.thermostat_average_temperature` | Room average (°C), pushed to the firmware |
| `sensor.thermostat_average_humidity` | Room average humidity, pushed to the firmware |
| `sensor.humidifier_effective_setpoint` | Auto (outdoor based) or manual setpoint, pushed to the firmware |
| `sensor.thermostat_target_set_temperature` | Room-set average (°F) for the current mode |
| `input_boolean.thermostat_use_*_temp` | Which rooms count; set per mode by `script.thermostat_set_mode` |

The firmware reads `sensor.lansing_st_weather_temp` and `sensor.lansing_st_weather_humidity` from HA.

## Temperature Units

- **ESPHome internal**: Celsius
- **ESPHome effective_temperature sensor**: Celsius
- **Home Assistant templates**: Convert as needed
- **Zigbee sensors**: Usually Fahrenheit (converted in templates)

## Important Patterns

### Default Values in Templates

Always provide defaults for sensor values to handle unavailability:
```yaml
{% set temp = states('sensor.some_sensor') | float(21) %}
{% set outdoor = states('sensor.outdoor') | float(0) %}
```

### Lambda Logging

Use ESP logging macros in ESPHome lambdas:
```cpp
ESP_LOGI("tag", "Info message: %s", variable);
ESP_LOGW("tag", "Warning message");
ESP_LOGD("tag", "Debug message: %.1f", float_value);
```

## Debugging Tips

### ESPHome Issues
- Check logs: `esphome logs thermostat-config/main.yaml`
- Increase log verbosity in `main.yaml` substitutions
- Boot lockout lasts ~60s - HVAC won't respond until cleared
- If device won't connect: Use fallback AP

### Home Assistant Issues
- Validate templates: Developer Tools → Template
- Check automation traces for the swarm automations (homelab-infra) before changing packages
- Remote sensors stale: check `input_boolean.thermostat_use_*_temp` and the room sensors' last report

## Branch Strategy

- `thermal-safety` is the working branch; PRs target it.
- `github_ref` in `main.yaml` pins the commit the device is built from. It changes only at flash time, with the owner on site.
