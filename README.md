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
| Switch | Power (only with a power switch configured, see below) |
| Sensor | Workouts: number of recorded workouts, the latest in its attributes |
| Select | Person: who is on the treadmill; workouts are recorded for them |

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
With a power switch configured it also gets a power button in the header, and the
status shows Off / Connecting… / Powering off… and the plug's power draw.
With one treadmill it finds the entities on its own. Optional settings:

```yaml
type: custom:ftms-treadmill-card
name: Treadmill            # header title (default: device name)
device_id: 0123abcd...     # pick a treadmill when you have more than one
entities:                  # override any entity the card picks
  speed: sensor.my_treadmill_speed
```

## Workout history

Every workout is recorded: it starts when the belt moves and ends when the treadmill
disconnects or the belt has been stopped for 5 minutes; workouts under 2 minutes of belt
movement are not kept. Each records start and end time, moving time, distance, calories,
elevation gain, lowest (held for 30 s or more), average and top speed and incline, and
average heart rate (fields the
treadmill does not send are left empty). The **Workouts** sensor counts them and carries
the latest one in its attributes, e.g. for a notification when a workout ends.

**Two or more people:** the treadmill has a **Person** select listing the people in
*Settings → People* (add a person without a login for anyone who has no account).
Workouts are recorded for whoever is selected when the workout ends. Pick the person on
the treadmill card (tap the name to switch) or from an automation, e.g. one remote
button per person. If someone forgot to switch, tap the name on the workout in the
history card to give it to the next person.

On first start after installing or updating, past workouts are rebuilt from the
sensors' recorded history (as far back as the recorder keeps it, 10 days by default).
An admin can remove one, e.g. a test run, with the websocket command
`{"type": "ftms_treadmill/workouts/delete", "device_id": ..., "start": ...}`.

The history card shows totals and a bar chart for the last week, month or year (tap a
total to chart it) and the latest workouts:

```yaml
type: custom:ftms-treadmill-history-card
name: Workout history      # header title
period: week               # week, month or year shown first
max_rows: 5                # recent workouts listed
person: person.alex        # only this person's workouts (default: everyone, with a filter)
device_id: 0123abcd...     # pick a treadmill when you have more than one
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

## Power plug (optional)

If the treadmill is powered from a smart plug, set it under *Settings → Devices & services →
FTMS Treadmill → Configure*: the **power switch** (any `switch`, `light` or `input_boolean`) and,
if the plug measures power, its **power sensor**. The treadmill then gets a **Power** switch:

- **On** switches the plug on; the integration connects as soon as the treadmill advertises.
- **Off** stops the belt, waits until speed and incline are 0 and, with a power sensor, the
  treadmill draws under 10 W (the incline motor keeps lowering the deck after it reports 0 %),
  then switches the plug off. If that does not happen within 90 s the plug stays on;
  the switch's `last_shutdown` attribute says why.
- When the plug goes off, the treadmill shows as unavailable straight away.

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
