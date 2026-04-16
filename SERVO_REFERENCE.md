# JARVIS Servo System Reference

## Hardware

| Servo | GPIO Pin | Type | Physical Position |
|-------|----------|------|-------------------|
| neck  | BCM 18   | SG90 | Head rotation     |
| arm_l | BCM 25   | SG90 | Left arm          |
| arm_r | BCM 23   | SG90 | Right arm         |

PWM: 500–2500µs pulse range, 50Hz via **pigpio daemon**.

## Current Angle Limits (.env)

| Servo | Min | Max | Center | Reverse |
|-------|-----|-----|--------|---------|
| neck  | 50° | 130° | 90°   | true    |
| arm_l | 20° | 150° | 120°  | false   |
| arm_r | 40° | 160° | 91°   | false   |

To change limits, edit `.env` (e.g. `SERVO_MAX_ANGLE_ARM_L=150`) and restart JARVIS.

## Architecture

```
User (slider/gesture/voice)
  ↓
_enqueue_servo(name, angle, priority, smooth, source)
  ↓
PriorityQueue(maxsize=50)
  ↓
_servo_worker (single background thread — ALL PWM I/O here)
  ↓
servo.smooth_move() or servo.set_angle() — always BLOCKING
  ↓
pigpio daemon (DMA-based PWM, -s 2 sample rate)
```

- **Priority**: 1=UI slider, 2=Gesture, 3=AI. Lower = higher priority.
- **Deadband**: 5° — slider moves < 5° are skipped to reduce jitter. Gestures (priority ≥ 2) bypass deadband.
- **Auto-detach**: 400ms after last move, PWM is turned off to prevent jitter.
- **Stale drop**: Commands older than 2s are discarded.

## pigpiod Configuration

**Critical**: Must run with `-s 2` (2µs sample rate) to prevent servo jitter.

```
# /etc/systemd/system/pigpiod.service
ExecStart=/usr/local/bin/pigpiod -l -t 0 -s 2
```

Default sample rate (5µs) causes visible SG90 fluctuation at rest.

## Common Problems & Fixes

### Servo jitters/fluctuates at rest
- **Cause**: pigpiod sample rate too high (default 5µs)
- **Fix**: `sudo killall pigpiod && sudo pigpiod -l -t 0 -s 2`
- **Permanent**: Edit `/etc/systemd/system/pigpiod.service`, add `-s 2`

### Servo not moving from web UI
- **Check**: `curl -sk https://localhost:5443/api/servo/status`
- **Check**: `curl -sk https://localhost:5443/api/servo/debug` (queue size, last source)
- **Common**: pigpiod not running → `pgrep -x pigpiod || sudo pigpiod -l -t 0 -s 2`

### Servo diagnostic page shows black/empty config
- **Cause**: `/api/servo/status` crashing (e.g. `int(None)` at boot)
- **Fix**: Status endpoint handles `None` current_angle gracefully (falls back to center)

### Arm doesn't go full up/down
- **Fix**: Increase max or decrease min in `.env`:
  ```
  SERVO_MIN_ANGLE_ARM_L=20
  SERVO_MAX_ANGLE_ARM_L=150
  ```
- Also update slider HTML in `web_ui.py` (`min=` / `max=` attributes)

### Multiple processes fighting over servo GPIO
- **Rule**: Only ONE process can control servos. `web_ui.py` OR `app.py`, never both.
- **Check**: `sudo lsof /dev/pigpio` or check for multiple pigpio connections

### Servo moves but UI slider doesn't update
- Auto-sync runs every 3s via `pollServoStatus()`
- If broken, check `/api/servo/status` returns valid JSON

## Key Files

| File | Purpose |
|------|---------|
| `actuators/servo.py` | Core Servo class, shared pigpio singleton |
| `web_ui.py` (servo section) | Queue worker, API endpoints, JS sliders |
| `tools/gesture_tools.py` | LangChain gesture tools (12 presets) |
| `.env` | All servo config (pins, angles, pulse, reverse) |
| `jarvis.service` | systemd service (User=root, pigpiod dep) |

## API Endpoints

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/api/servo/status` | GET | All servo states + config |
| `/api/servo/debug` | GET | Queue size, last source per servo |
| `/api/servo/move` | POST | `{servo, angle, smooth}` — queued move |
| `/api/servo/relax` | POST | `{servo}` — detach PWM |
| `/api/servo/raw` | POST | `{servo, pulse_us}` — direct pulse (diagnostic) |
| `/api/servo/zero` | POST | `{servo}` — PWM off |
| `/servo_diag` | GET | Diagnostic page (angle/pulse modes, sweep, log) |

## Gesture Presets (12)

wave, namaste, nod_yes, nod_no, raise_both, salute, think, dance, alert, relax, point_left, point_right

Aliases: hi→wave, pranam→namaste, yes→nod_yes, no→nod_no

## Quick Test (CLI)

```bash
# Direct pigpio test (bypass JARVIS)
sudo python3 -c "
import pigpio, time
pi = pigpio.pi()
pi.set_servo_pulsewidth(18, 1500)  # neck center
time.sleep(2)
pi.set_servo_pulsewidth(18, 0)     # release
pi.stop()
"

# Via API
curl -sk -X POST https://localhost:5443/api/servo/move \
  -H 'Content-Type: application/json' \
  -d '{"servo":"neck","angle":90,"smooth":true}'
```
