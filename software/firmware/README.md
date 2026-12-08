# Firmware Layer

**Layer 5** of the Sipher architecture — MicroPython on the Pico 2 W (RP2350).
See `docs/ARCHITECTURE.md` for full spec.

## Key Files

| File | Purpose |
|---|---|
| `main.py` | Boot coordinator; settles the board, then starts `pico_main`. |
| `pico_main.py` | Sensor polling loop, PCA9685 servo output, JSON serial telemetry. |
| `boot_logo.py` | Blits the `anime.rgb565` framebuffer to the ILI9341 at boot. |
| `ili9341.py` | ILI9341 240x320 TFT driver (SPI0). |
| `nrf24l01.py` | nRF24L01+ 2.4 GHz radio driver (SPI0, shared with the TFT). |
| `show_image_now.py` | Dev helper: draw `anime.rgb565` once via `mpremote`, bypassing the main loop. |

## Flash

```bash
mpremote connect /dev/ttyACM0 cp main.py pico_main.py boot_logo.py ili9341.py nrf24l01.py :
mpremote connect /dev/ttyACM0 cp anime.rgb565 :
mpremote connect /dev/ttyACM0 reset
```

`anime.rgb565` is a generated 320x240 framebuffer and is not tracked in git;
copy it to the Pico separately.

## Low-battery TFT takeover

Below **5.0 V** on the INA219 bus the firmware takes over the TFT with the
uploaded battery image (`anime.rgb565`), blinking only its red level bar; it
returns to the previous view at **6.0 V**. If the image is missing it falls
back to a drawn glyph. Thresholds and the layout live in
`tft_render_low_battery()` and the `_BATT_*` constants in `pico_main.py`.

Bench-test it without a low rail:

```bash
curl -X POST "http://<pi>:8888/api/bridge_cmd" \
     -H "Content-Type: application/json" \
     -d '{"cmd":"low_batt_demo","v":4.7}'
curl -X POST "http://<pi>:8888/api/bridge_cmd" \
     -H "Content-Type: application/json" \
     -d '{"cmd":"low_batt_demo","off":true}'
```

Over USB the Pico expects the same JSON as one line:
`{"cmd": "low_batt_demo", "v": 4.7}`. Full behaviour, tuning and the ROS
form: `docs/hardware/tft-low-battery.md`.

## Voice chat on the TFT

`pico_main.py` accepts a `voice` command that renders a full-screen chat view
(what you said + Sipher's answer) for `hold_ms`, then returns to the dashboard:

```json
{"cmd": "voice", "state": "reply", "user": "what is my battery", "text": "It is 7.4 volts.", "hold_ms": 15000}
```

`state` is `listening`, `hearing`, `reply` or `clear`. The Pi pipeline is:

```
software/voice/agent.py -> POST /api/voice/log
  -> control/command_endpoint.py -> /cmd_raw (ROS 2) -> sipher_ros driver
  -> USB serial {"cmd":"voice",...} -> tft_render_chat()
```

Disable the mirror with `SIPHER_TFT_VOICE=0` on the command endpoint service;
`SIPHER_TFT_VOICE_HOLD_MS` sets how long the chat stays on screen (default
15000 ms). Low-battery takeover still has priority over the chat view.
