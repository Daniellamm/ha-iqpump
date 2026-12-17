# Jandy iQPUMP01 — Home Assistant Integration

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![GitHub Release](https://img.shields.io/github/release/Daniellamm/ha-iqpump.svg)](https://github.com/Daniellamm/ha-iqpump/releases)
[![Validate](https://github.com/Daniellamm/ha-iqpump/actions/workflows/validate.yml/badge.svg)](https://github.com/Daniellamm/ha-iqpump/actions/workflows/validate.yml)

A Home Assistant custom integration for the **Jandy iQPUMP01** Wi-Fi interface module (`i2d` device type). The built-in `iaqualink` core integration does not support this device type — this integration fills that gap.

## Features

| Entity | Type | Description |
|---|---|---|
| Pump Power | Switch | Turn the pump on or off |
| Pump RPM | Sensor | Current motor speed in RPM |
| Power Draw | Sensor | Real-time power consumption in watts |
| Motor Temperature | Sensor | Reported motor temperature |
| Target RPM | Sensor | Current target reported by the controller |
| Custom Speed RPM | Number (slider) | Adjust speed in custom mode within the reported limits |
| Operating Mode | Sensor | Controller mode, independently of motor on/off and measured speed |
| Pump Schedule | Sensor | Number of enabled programs, with the complete ordered program list in attributes |
| Next Scheduled Start | Timestamp | Next planned program start, even during a manual override |
| Return to Schedule | Button | Explicitly hand control back to the existing programs |

The integration polls every 30 seconds. If automatic recovery fails, reconnect with the original account. New sessions verify access to the configured pump. Session tokens stay in memory.

### Edit the weekly schedule in 1.2.0

Add the following card to a dashboard or pop-up. Replace the example entity with your Pump Schedule sensor. Restart Core after installation and refresh the browser to load the bundled card.

```yaml
type: custom:iqpump-schedule-editor
entity: sensor.example_pump_schedule
```

The signed-in user needs read access to the schedule sensor and control permission for the matching pump power switch. Home Assistant checks both permissions on the server. Opening **Manage schedules** loads the current programs. Change the enabled switches, names, days, times or RPM and use **Review changes** to inspect the entire week. Programs that run past midnight use the day on which they start. Disable the final program to keep an inactive schedule.

**Apply weekly schedule** replaces the program list and could change circulation immediately. The confirmation expires in three minutes. The integration reads the controller again, checks for changes to the schedule, operating mode or limits, and verifies a local backup before sending one write. It requires an acknowledgement and a separate matching readback. If confirmation fails, check iAquaLink before proceeding. The integration does not automatically repeat or reverse the write.

The previous ten pre-save copies are kept in private Home Assistant storage per config entry. **Load backup** opens the latest copy as a draft for review. No automatic save occurs. A schedule backup contains times and program names. Protect Home Assistant backups accordingly.

The [public i2d request example](https://github.com/flz/iaqualink-py/issues/36#issuecomment-2065378348) documents the schedule fields and write request. The tests use a simulated controller and cover denied access, overlaps, invalid values, concurrent changes and failed verification. A third-party app can still change the schedule between the preflight read and the write, and firmware may acknowledge writes differently.

### Schedule support in 1.1.0

Pump Power **On** requests Custom mode. **Off** requests Stop. **Return to Schedule** requests Auto and may start or stop the motor immediately. It checks the current mode, skips a redundant command and verifies the controller's reply and subsequent mode. No setup, refresh or schedule read changes the operating mode or edits a program.

The integration reads the program list at startup and every 15 minutes. Normal polls recalculate planned times using the pump's reported time zone. A rejected or unrecognized list clears the previous schedule and leaves motor readings available. Check `read_status`, `fetched_at`, `timezone` and `time_status` on Pump Schedule. Program data and names are visible to users with access to this entity.

- Each row in `programs` includes a one-based `slot`, `name`, `enabled`, `days`, `start`, `stop`, `rpm` and `in_window`. Overnight windows use the selected start day. Stop times are exclusive.
- `in_window_slots` lists all matching planned windows. `next_slots` includes ties at the next start. Missing time zones and ambiguous clock changes can leave times unknown. A planned start does not guarantee a motor start, especially during overrides or overlapping windows.
- Operating Mode exposes `reported_span` and `span_active` when supported. Span −1 means no active span. The controller's raw span index is kept separate from the displayed slot numbers.

The [community i2d protocol reference](https://github.com/flz/iaqualink-py/blob/master/docs/reference/systems/i2d.md) describes the command envelope. The [April 2024 controller report](https://github.com/flz/iaqualink-py/issues/36) describes the Sunday-first weekly records. Compare the readings with iAquaLink before relying on them for a particular firmware.

Run offline checks from the repository root with `python3 -B -m unittest discover -s tests`. To roll back, first confirm the intended mode in iAquaLink, then reinstall the previous component revision through HACS and restart Core. Reinstalling code cannot undo an equipment change.

### Command confirmation in 1.0.1

Each change checks the current state, sends at most one write and requires the controller to echo the requested setting. A separate read must then confirm the change. A slow or unexpected reply can leave the outcome uncertain even if the pump changed. Check the actual state before retrying. A missing or unfamiliar run state appears as unknown.

RPM changes require custom mode. The slider never changes operating mode or sets a timer. Remote writes are blocked in service mode. Use the controller for modes the integration does not support.

The request format and write echo follow [the community i2d client](https://github.com/tkhduracell/ha-iaqualink-i2d/blob/main/custom_components/iaqualink_i2d/api.py) and [iQPump01 field notes](https://github.com/CLARENNE-Q/iaqualink_iqpump01/blob/main/docs/FIELD_NOTES.md). Firmware compatibility and readback timing remain unverified for this revision.

## Requirements

- Home Assistant 2024.12.0 or later for managed options flows
- A Jandy iQPUMP01 registered and working in the **iAqualink** mobile app
- Your iAqualink account credentials (email + password)

## Installation

### Via HACS (recommended)

1. Open HACS in Home Assistant.
2. Click **Integrations → ⋮ → Custom repositories**.
3. Add `https://github.com/Daniellamm/ha-iqpump` with category **Integration**.
4. Search for **Jandy iQPUMP01** and click **Download**.
5. Restart Home Assistant.

### Manual

1. Copy the `custom_components/iqpump/` folder to your HA `config/custom_components/` directory.
2. Restart Home Assistant.

## Setup

1. Go to **Settings → Devices & Services → Add Integration**.
2. Search for **iQPUMP** and select it.
3. Enter your iAqualink email and password.
4. The integration discovers your pump automatically. If you have multiple iQPUMP01 devices you will be prompted to pick one.

## Debug Logging

Add the following to `configuration.yaml` to enable verbose logging:

```yaml
logger:
  default: warning
  logs:
    custom_components.iqpump: debug
```

## Known Limitations & Field Name Verification

For a compatibility report, include the integration version, operation and sanitized field names or data types. Never share account details, credentials, serial numbers, raw API payloads or unredacted logs.

## Contributing

PRs are welcome. Please open an issue first to discuss any significant change.

## License

MIT License — see [LICENSE](LICENSE).

## Credits

Reverse-engineering references:
- [tekkamanendless/iaqualink](https://github.com/tekkamanendless/iaqualink) — Go client, best existing API docs
- [flz/iaqualink-py](https://github.com/flz/iaqualink-py) — Python library used by the HA core integration
- [galletn/iaqualink](https://github.com/galletn/iaqualink) — Custom HA component for i2d robot type
- [HA core issue #134356](https://github.com/home-assistant/core/issues/134356) — Open bug tracking i2d support
