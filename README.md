# ClimateOrchestrator

Firmware and Home Assistant configuration for the smart thermostat: an ESP32-S3 running ESPHome that drives a two-stage furnace, the humidifier and cooling, with the Ecobee kept as a passthrough fallback.

The thermostat runs the heat on its own. Home Assistant supplies room temperatures, outdoor weather and setpoints, and runs the scheduling around it. If Home Assistant is down, the firmware falls back to its local DHT22 sensor and keeps heating.

## What is in this repo

```
ClimateOrchestrator/
├── thermostat-config/        # ESPHome firmware (the source of truth for the device)
│   ├── main.yaml             # Entry point: substitutions, github_ref, package includes
│   ├── secrets.yaml.example  # Placeholders; copy to secrets.yaml for local checks
│   └── packages/             # hardware, globals, sensors, switches, numbers, buttons,
│                             # climate, scripts, intervals, esphome-core, network/
├── packages/                 # Home Assistant YAML packages (source of truth)
│   ├── thermostat_helpers.yaml
│   ├── thermostat_room_sets.yaml
│   └── thermostat_sensors.yaml
└── tests/                    # Firmware rule checks (relay ownership, handoff timing; arrive with PR #4)
```

See `thermostat-config/README.md` for the firmware layout, safety interlocks and build options.

## What Home Assistant needs

Home Assistant runs three groups of things for the thermostat. The full list, with why each item stays, is on Linear LAB-608.

**1. YAML packages from this repo (`packages/`)**

| Package | Provides | Used by |
| --- | --- | --- |
| `thermostat_room_sets.yaml` | `sensor.thermostat_average_temperature` (°C, rooms per mode, stale rooms drop out), `sensor.thermostat_target_set_temperature` (°F) | Pushed to the firmware as the remote temperature; mode control, stage 2 assist, recovery watch, vacation hold |
| `thermostat_sensors.yaml` | `sensor.thermostat_average_humidity`, `sensor.humidifier_auto_setpoint`, `sensor.humidifier_effective_setpoint`, `sensor.thermostat_system_mismatch_status`, `sensor.thermostat_heating_cycles_last_hour` | Pushed to the firmware (humidity, humidifier setpoint); Alerts & Monitoring |
| `thermostat_helpers.yaml` | Room toggles `input_boolean.thermostat_use_{living_room,bedroom,kitchen,office}_temp`, humidifier manual setpoint, `input_select.house_mode`, `input_boolean.ecobee_passthrough_on_vacation`, cycle and humidifier counters | Mode control sets the room toggles; Data & Control; Alerts & Monitoring |

**2. Swarm-managed UI automations, scripts and helpers** (source: `bmobytes/homelab-infra`, `homeassistant/automations`, `scripts`, `helpers`)

- Automations: Thermostat: Data & Control, mode control, model publish, recovery watch, stage 1 calibration mornings, wake preheat, stage 2 assist, stage 2 backstop delay, relay self-heal; Vacation: thermostat hold and cat guard.
- Scripts: `thermostat_set_mode`, `thermostat_relay_resync`, `vacation_thermostat_hold`.
- Helpers: `helpers/thermostat*.json` (setpoints per mode, wake and night times, mode select, hold timer, smart and schedule switches, model rates, calibration, stage 2 assist).

**3. The owner's own automation:** Thermostat: Alerts & Monitoring.

### What the firmware needs from Home Assistant

- `sensor.lansing_st_weather_temp` and `sensor.lansing_st_weather_humidity` (outdoor, via the `homeassistant` sensor platform; set in `main.yaml` substitutions).
- The four API services it exposes, called by Data & Control: `esphome.smart_thermostat_set_remote_temperature`, `_set_remote_humidity`, `_set_ecobee_temperature`, `_set_humidifier_setpoint`.

Nothing in Home Assistant is required for the relays to work. HA writes a few firmware settings (stage 2 delay, the stage 2 buttons, passthrough) through the swarm automations above.

## Deploying

### Home Assistant packages

The files in `packages/` are copied to `/config/packages/` on the production Home Assistant. `configuration.yaml` loads them with `packages: !include_dir_merge_named packages/`.

1. Take an HA backup.
2. Copy the changed files to `/config/packages/`.
3. Run the config check (`ha core check`).
4. Reload only the domains that changed (`template.reload`, `input_boolean.reload`, `input_number.reload`, `counter` needs a restart).
5. Remove registry entries for any entity you deleted (they stay as "restored, unavailable" otherwise).

A read-only mirror of `/config` is kept in `bmobytes/homelab-infra` `homeassistant/config/`; it is regenerated from HA, not edited.

### Firmware

The device is built by the ESPHome builder in Home Assistant from `thermostat-config/main.yaml`, which loads its packages from GitHub at the commit or branch in `github_ref`.

- Never flash or OTA without the owner on site and their explicit OK. This firmware runs the only heat source in the house.
- Check locally before a PR: copy `secrets.yaml.example` to `secrets.yaml`, then `esphome config thermostat-config/main.yaml` and `esphome compile thermostat-config/main.yaml`.

## History

The original Home Assistant side was a YAML "thermal model" that learned heating rates per preset and tuned the stage 2 delay. It was retired in November 2026 (Linear LAB-179/LAB-193): its learning automations failed, and the swarm automations above replaced it. Its packages, dashboards and design notes were removed from this repo on 2026-12-29 (LAB-608). They remain in git history before that commit.
