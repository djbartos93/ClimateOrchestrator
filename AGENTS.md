# AGENTS.md

Guide for AI agents working in ClimateOrchestrator. Read `CLAUDE.md` for the architecture and `README.md` for what Home Assistant needs.

## Rules

- This firmware runs the only heat source in the house. Never flash or OTA without the owner on site and their explicit OK.
- PRs target `thermal-safety`. Firmware changes (`thermostat-config/`) need one Codex Reviewer review with no blocking findings before merge.
- Review firmware for relay safety: minimum on/off times, boot lockout, passthrough vs climate relay ownership, behaviour when HA or the Ecobee is offline.
- Before removing or renaming an entity, check its consumers: the swarm automations, scripts and helpers in `bmobytes/homelab-infra` `homeassistant/`, HA dashboards, the packages here and the firmware.
- No real secrets in the repo: only `!secret` references and `secrets.yaml.example` placeholders.

## Checks before a PR

```bash
cp thermostat-config/secrets.yaml.example thermostat-config/secrets.yaml   # placeholders, never commit
esphome config thermostat-config/main.yaml
esphome compile thermostat-config/main.yaml     # for any change under thermostat-config/
yamllint -d relaxed <changed yaml>
hass --script check_config -c <dir>             # when packages/ change
```

`main.yaml` loads its packages from GitHub at `github_ref`. To check local package edits, point the includes at the local files in a scratch copy rather than editing `github_ref`.

## Where things live

| Task | Files |
| --- | --- |
| Relay, stage 2, passthrough logic | `thermostat-config/packages/climate.yaml`, `scripts.yaml`, `switches.yaml`, `intervals.yaml` |
| Tuning numbers | `thermostat-config/packages/numbers.yaml` |
| HA room averages, humidifier setpoint, helpers | `packages/thermostat_*.yaml` |
| HA mode control, preheat, stage 2 assist, relay self-heal | `bmobytes/homelab-infra` `homeassistant/automations`, `scripts`, `helpers` |

## Conventions

- ESPHome entity ids start with `smart_thermostat_`.
- Firmware temperatures are Celsius; HA setpoints and the Zigbee room sensors are Fahrenheit.
- Template sensors: give every `float`/`int` filter a default and keep `unique_id`s stable.
