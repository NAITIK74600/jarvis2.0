"""
JARVIS Servo Control — standalone development/debug Flask backend.

⚠️  DO NOT run alongside web_ui.py — they share the same pigpio connection
    and will fight over servo control.  web_ui.py is the production server.

Reads all servo config from .env   (SERVO_PIN_NECK, SERVO_MIN_ANGLE_NECK …)
Uses actuators/servo.py Servo class backed by the shared pigpio connection.
NEVER calls pigpio.pi() directly — the shared connection in servo.py owns it.

Run:
    sudo -E .venv/bin/python3 app.py
Then open:  http://<pi-ip>:5000
"""

import os
import sys
import signal
import threading

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from dotenv import load_dotenv
load_dotenv(os.path.join(SCRIPT_DIR, '.env'), override=True)

from flask import Flask, request, jsonify, send_from_directory
from actuators.servo import Servo, stop_shared_pigpio

app = Flask(__name__)

# ── Servo configuration from .env ─────────────────────────────────────────

def _int(key, default):
    try:
        return int(os.getenv(key, default))
    except (TypeError, ValueError):
        return int(default)


def _bool(key, default=False):
    v = os.getenv(key, str(default)).strip().lower()
    return v in ("1", "true", "yes")


# Each tuple: (name, env_suffix, fallback_pin, fallback_min, fallback_max, fallback_center)
_SERVO_DEFS = [
    ("neck",  "NECK",  18, 40,  130, 90),
    ("arm_l", "ARM_L", 25, 10,  160, 120),
    ("arm_r", "ARM_R", 23, 10,  160, 91),
]

# Build servo objects.  If pigpio is unavailable the Servo is created but
# marked unavailable; /status reflects that and the UI disables those cards.
SERVOS: dict[str, Servo] = {}
SERVO_META: dict[str, dict] = {}
_servo_locks: dict[str, threading.Lock] = {}

for _name, _suf, _def_pin, _def_min, _def_max, _def_center in _SERVO_DEFS:
    pin        = _int(f"SERVO_PIN_{_suf}",       _def_pin)
    min_pulse  = _int(f"SERVO_MIN_PULSE_{_suf}",  500)
    max_pulse  = _int(f"SERVO_MAX_PULSE_{_suf}",  2500)
    min_angle  = _int(f"SERVO_MIN_ANGLE_{_suf}",  _def_min)
    max_angle  = _int(f"SERVO_MAX_ANGLE_{_suf}",  _def_max)
    center     = _int(f"SERVO_CENTER_{_suf}",      _def_center)
    reverse    = _bool(f"SERVO_REVERSE_{_suf}",    False)

    s = Servo(
        pin=pin,
        min_pulse=min_pulse,
        max_pulse=max_pulse,
        min_angle=min_angle,
        max_angle=max_angle,
        reverse=reverse,
        verbose=False,
    )
    # Set starting position to center.
    if s.pi is not None:
        s.current_angle = center

    SERVOS[_name]       = s
    _servo_locks[_name] = threading.Lock()
    SERVO_META[_name]   = {
        "name":          _name,
        "pin":           pin,
        "min_angle":     min_angle,
        "max_angle":     max_angle,
        "center_angle":  center,
    }


# ── Routes ─────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    """Serve the servo-control web UI."""
    return send_from_directory(SCRIPT_DIR, 'index.html')


@app.route('/status')
def status():
    """Return current state of all servos.

    Response shape expected by index.html:
        {
          "neck":  { available, name, pin, min_angle, max_angle, current_angle, center_angle },
          "arm_l": { … },
          "arm_r": { … }
        }
    """
    out = {}
    for name, servo in SERVOS.items():
        meta = SERVO_META[name]
        current = servo.current_angle
        if current is None:
            current = meta["center_angle"]
        out[name] = {
            **meta,
            "available":     servo.pi is not None and getattr(servo.pi, 'connected', False),
            "current_angle": int(current),
        }
    return jsonify(out)


@app.route('/move', methods=['POST'])
def move():
    """Move a servo to a requested angle.

    Request body: { "servo": "neck"|"arm_l"|"arm_r", "angle": <int> }
    Response:     { "status": "ok", "servo": <name>, "actual_angle": <int> }
    """
    data = request.get_json(silent=True) or {}
    name  = data.get('servo', '')
    angle = data.get('angle')

    if name not in SERVOS:
        return jsonify({"error": f"Unknown servo '{name}'.  Valid: {list(SERVOS)}"}), 400

    if angle is None:
        return jsonify({"error": "Missing 'angle' field"}), 400

    try:
        angle = int(angle)
    except (ValueError, TypeError):
        return jsonify({"error": "angle must be an integer"}), 400

    servo = SERVOS[name]
    meta  = SERVO_META[name]

    if servo.pi is None or not getattr(servo.pi, 'connected', False):
        return jsonify({"error": f"Servo '{name}' unavailable (pigpiod not connected)"}), 503

    # Clamp to safe range.
    angle = max(meta["min_angle"], min(meta["max_angle"], angle))

    # Serialise per-servo to prevent simultaneous commands on the same pin.
    with _servo_locks[name]:
        servo.smooth_move(angle, step=3, delay=0.015, blocking=True)

    return jsonify({"status": "ok", "servo": name, "actual_angle": angle})


# ── Graceful shutdown ──────────────────────────────────────────────────────

def _shutdown(signum, frame):
    print("[APP] Shutting down — detaching all servos …")
    for s in SERVOS.values():
        try:
            s.cleanup()
        except Exception:
            pass
    stop_shared_pigpio()
    sys.exit(0)


signal.signal(signal.SIGINT,  _shutdown)
signal.signal(signal.SIGTERM, _shutdown)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description="JARVIS Servo Control")
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=5000)
    args = parser.parse_args()

    print(f"[APP] Servo control server  →  http://{args.host}:{args.port}")
    for name, meta in SERVO_META.items():
        s = SERVOS[name]
        avail = s.pi is not None and getattr(s.pi, 'connected', False)
        print(f"  {name:8s}  BCM {meta['pin']:2d}  "
              f"range {meta['min_angle']}°–{meta['max_angle']}°  "
              f"center {meta['center_angle']}°  "
              f"{'OK' if avail else 'UNAVAILABLE'}")

    app.run(host=args.host, port=args.port, threaded=True)
