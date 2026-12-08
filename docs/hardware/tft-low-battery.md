# TFT low-battery charger warning

The Pico takes over the ILI9341 whenever the INA219 bus voltage drops below
**5.00 V** and shows a full-screen "connect the charger" animation.

## Behaviour

| Condition | Result |
|---|---|
| `voltage_v < 5.00` | Enter the warning screen immediately |
| `voltage_v >= 6.00` | Leave the warning and restore the previous view |
| 5.00 – 6.00 V | Stay in the warning (hysteresis, avoids flicker while charging) |

The screen overrides every view — dashboard, servo screen and the image view.
When the rail recovers, the Pico repaints whatever was active before (dashboard,
servo screen or `anime.rgb565`).

What is shown:

- the uploaded battery image (`anime.rgb565` in Pico flash: white battery
  outline + bolt on black, red level bar at the left), full-screen
- the only animation is that red bar blinking at 1 Hz (0.5 s on, 0.5 s off):
  on the off half-cycle the firmware blacks out just the bar rectangle
  (`_LB_BAR_RECT` in `pico_main.py`) after blitting the image

If `anime.rgb565` is missing or unreadable, the firmware falls back to a
drawn battery glyph with the same blinking bar.

The animation runs at 4 fps (250 ms per frame) so it stays cheap on the Pico.
The frame buffer is released as soon as the warning clears.

Note on colour order: this TFT renders the image byte stream in BGR order, so
`anime.rgb565` must be packed BGR565 (blue in the high bits), big-endian —
an RGB-packed red bar displays blue. `software/firmware/low_battery.rgb565`
is the converted low-battery image in that packing.

## Tuning

All thresholds live together in `software/firmware/pico_main.py`:

```python
_BATT_WARN_V = 5.0        # enter warning below this
_BATT_CLEAR_V = 6.0       # leave warning at or above this (battery charged)
_BATT_ANIM_MS = 250       # animation frame period
```

The icon is a fixed warning glyph, not a fuel gauge; it does not scale with the
measured voltage.

## Bench test (no low battery needed)

Force the screen on and off with the firmware command:

```bash
# via the bridge HTTP API (recommended)
curl -X POST "http://<pi>:8888/api/bridge_cmd" \
     -H "Content-Type: application/json" \
     -d '{"cmd":"low_batt_demo","v":4.7}'
curl -X POST "http://<pi>:8888/api/bridge_cmd" \
     -H "Content-Type: application/json" \
     -d '{"cmd":"low_batt_demo","off":true}'

# over USB the Pico expects exactly this JSON line
{"cmd": "low_batt_demo", "v": 4.7}

# via the ROS 2 passthrough topic
ros2 topic pub --once /cmd_raw std_msgs/String "{data: '{\"cmd\":\"low_batt_demo\",\"v\":4.7}'}"
```

The demo holds the warning regardless of the real rail voltage; `off` returns
to the live reading (which re-enters the warning if the rail is genuinely low).

## Telemetry

`cmd_sensors` now includes:

| Field | Meaning |
|---|---|
| `batt_warn` | `true` while the charger takeover is active |
| `batt_demo` | `true` while the bench demo is forcing the screen |

The battery **status LED** keeps its own threshold (`_BATTERY_LOW_V = 5.5` in
`pico_main.py`) so the LED warns earlier than the screen.
