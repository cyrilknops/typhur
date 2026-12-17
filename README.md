# Typhur for Home Assistant

Custom integration for the **Typhur Sync** wireless meat thermometers (Sync Dual, Sync Quad, Sync One …).
Log in with your Typhur account in Home Assistant: no add-on, no MQTT broker, no YAML.

> The Typhur API is not official. This integration talks to the same cloud as the Typhur app.
> Typhur can change it at any time. All data goes through the Typhur cloud; there is no local route.

## Entities

Per thermometer: base battery, Wi-Fi signal.

Per probe (they appear when the probe sends data):

| Entity | Notes |
|---|---|
| Temperature, ambient temperature, target temperature | °C (HA can show °F) |
| Battery, state | state as the cloud sends it (for example `cooking`, `idle`) |
| **Ready at** | estimate from the rise of the last minutes; empty while it does not rise or without a target |
| **Target reached** (binary sensor) | on from the target until 2 °C under it |

Event **`typhur_target_reached`** (once per cook): `device_id`, `device_name`, `probe`, `temperature`, `target`.

```yaml
# Example automation trigger
trigger:
  - trigger: event
    event_type: typhur_target_reached
```

Not possible yet: set the target from Home Assistant (the command is not known).

## Install

1. HACS → custom repository `cyrilknops/typhur`, type *Integration*, or copy `custom_components/typhur` to `config/custom_components/typhur`.
2. Restart Home Assistant, then *Settings → Devices & services → Add integration → Typhur*.
3. Give your Typhur e-mail, password, region (EU or US) and your country code (for example `BE`).
   A wrong country code gives an empty device list.

The password is not kept, only its MD5 hash (that is what the Typhur API takes), so the integration can log in again
when its token expires. The MQTT client certificate is kept in `.storage` and is removed with the integration.

Used the Typhur Bridge add-on before? Remove it after this integration works, so the account does not have two cloud connections.

## Licence

MIT
