#!/usr/bin/env bash
set -euo pipefail

# Activates the virtualenv (created by setup_env.sh) and runs main.py
VENV_DIR=".venv"

if [ ! -d "$VENV_DIR" ]; then
  echo "Virtualenv not found. Run ./setup_env.sh first." >&2
  exit 3
fi

# Block dual-instance: if jarvis.service (web_ui.py) is already running,
# running main.py too will create a second pigpiod client that fights for
# servo pins BCM 18/25/23 — causing servos to hang or not respond.
if pgrep -f "web_ui.py" > /dev/null 2>&1; then
  echo "ERROR: jarvis.service (web_ui.py) is already running." >&2
  echo "Stop it first before starting main.py:" >&2
  echo "    sudo systemctl stop jarvis" >&2
  exit 1
fi

# Start pigpiod if not running (required for servo control)
if ! pgrep -x "pigpiod" > /dev/null; then
    echo "Starting pigpio daemon..."
    sudo /usr/local/bin/pigpiod 2>/dev/null || sudo pigpiod 2>/dev/null || true
    sleep 1
fi
if pgrep -x "pigpiod" > /dev/null; then
    echo "✓ pigpio daemon running"
else
    echo "⚠ pigpio daemon could not start - servos may not work"
fi

# shellcheck source=/dev/null
source "$VENV_DIR/bin/activate"

# Enable MQ-3 alcohol sensor
export MQ3_ENABLED=true

# Configure Bluetooth microphone before starting
./fix_bluetooth_mic.sh 2>/dev/null || true

# Expose PulseAudio/PipeWire socket explicitly so root process can connect
# (sudo -E preserves XDG_RUNTIME_DIR but libpulse rejects uid mismatch without PULSE_SERVER)
PULSE_UID=$(id -u)
PULSE_SOCK="/run/user/${PULSE_UID}/pulse/native"
if [ -S "$PULSE_SOCK" ]; then
    export PULSE_SERVER="unix:${PULSE_SOCK}"
fi
export PULSE_COOKIE="${HOME}/.config/pulse/cookie"

echo "Running JARVIS (main.py) in virtualenv (sudo)..."
# Use venv python3 directly under sudo so all installed packages are found
exec sudo -E "$VENV_DIR/bin/python3" main.py
