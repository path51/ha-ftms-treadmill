# FTMS Treadmill for Home Assistant

A Home Assistant custom integration for Bluetooth LE treadmills that implement the
standard **Fitness Machine Service (FTMS, `0x1826`)**. It reads live workout data
and lets you start, stop, and set speed and incline.

Tested on the **Wellfit TM029**. Other FTMS treadmills should work; reports are welcome.

## Entities

| Type | Entities |
|---|---|
| Sensors | Speed, average speed, incline, distance, elevation gain, calories, heart rate, elapsed time, remaining time, power |
| Numbers | Target speed, target incline (limits come from the treadmill) |
| Buttons | Start, stop, pause, reset |

Sensors only update for the fields your treadmill sends; others stay `unknown`.
The target speed control uses mph when Home Assistant's unit system is US customary,
and km/h when it is metric.

## Dashboard card

The integration ships a treadmill card and loads it automatically, so no dashboard
resource is needed. Add it to a dashboard with:

```yaml
type: custom:ftms-treadmill-card
```

It shows live speed and incline with +/- controls (enabled while the belt is running),
time, distance, calories and heart rate, and Start / Pause / Stop / Reset buttons.
With one treadmill it finds the entities on its own. Optional settings:

```yaml
type: custom:ftms-treadmill-card
name: Treadmill            # header title (default: device name)
device_id: 0123abcd...     # pick a treadmill when you have more than one
entities:                  # override any entity the card picks
  speed: sensor.my_treadmill_speed
```

## Install

**HACS:** add `https://github.com/path51/ha-ftms-treadmill` as a custom repository
(category: Integration), install **FTMS Treadmill**, and restart Home Assistant.

**Manual:** copy `custom_components/ftms_treadmill` into your Home Assistant
`config/custom_components/` folder and restart.

Home Assistant needs a Bluetooth adapter or an ESPHome Bluetooth proxy within range of
the treadmill.

## Setup

Turn the treadmill on. Home Assistant should discover it and offer to set it up; you
can also add **FTMS Treadmill** from *Settings → Devices & services* and pick it from
the list of nearby treadmills.

## Notes

- A treadmill accepts only one Bluetooth connection. While Home Assistant is connected,
  the treadmill's phone app (or Zwift, Kinomap, etc.) cannot connect.
- Many treadmills ignore speed and incline changes until the belt is running: press
  **Start** first.
- This integration can move the belt. Take care with automations that start it or
  change its speed while someone is on it.
- Treadmills that use a proprietary Bluetooth protocol instead of FTMS are not supported.

## License

MIT
